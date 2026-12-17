"""
AI Bridge MCP Server
로컬 파일 큐 기반의 경량 MCP 브리지
"""

import os
import sys
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

# 필수 필드 및 타입 스키마
REQUIRED_SCHEMA = {
    "id": str,
    "title": str,
    "created_at": str,
    "goal": str,
    "steps": list,
    "constraints": list,
    "output_format": str,
    "require_approval": bool,
    "status": str,
}

# Google Drive 동기화 충돌 사본 파일명 패턴 (예: " (1).json", "conflicted copy", "충돌 사본")
GDRIVE_CONFLICT_PATTERN = re.compile(
    r"(\s*\(\d+\)|conflicted copy|충돌 사본)", re.IGNORECASE
)

# task_id 엄격한 정규식: 영숫자, 하이픈, 언더스코어로 1~64자
TASK_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


def get_iso_now() -> str:
    """현재 시각을 ISO-8601 UTC 형식으로 반환"""
    return datetime.now(timezone.utc).isoformat()


class AIBridge:
    """로컬 파일 큐 기반의 작업 관리 브리지 코어 로직"""

    def __init__(self, base_dir: Optional[Union[str, Path]] = None):
        if base_dir is None:
            raw_dir = os.environ.get("AI_BRIDGE_DIR", "./ai-bridge")
            self.base_dir = Path(raw_dir).resolve()
        else:
            self.base_dir = Path(base_dir).resolve()

        self.inbox_dir = self.base_dir / "inbox"
        self.in_progress_dir = self.base_dir / "in_progress"
        self.outbox_dir = self.base_dir / "outbox"
        self.archive_dir = self.base_dir / "archive"
        self.failed_dir = self.base_dir / "failed"

        self.ensure_directories()

    def ensure_directories(self) -> None:
        """필요한 5개 하위 디렉터리 자동 생성"""
        for folder in [
            self.inbox_dir,
            self.in_progress_dir,
            self.outbox_dir,
            self.archive_dir,
            self.failed_dir,
        ]:
            folder.mkdir(parents=True, exist_ok=True)

    def validate_task_id(self, task_id: str) -> Optional[str]:
        """
        task_id 정규식 ^[a-zA-Z0-9_-]{1,64}$ 엄격 검증.
        유효하면 None, 실패 시 에러 메시지 반환.
        """
        if not isinstance(task_id, str):
            return "오류: task_id는 문자열이어야 합니다."
        if not TASK_ID_PATTERN.match(task_id):
            return (
                f"오류: 유효하지 않은 task_id입니다 ('{task_id}'). "
                "영숫자, '-', '_'로만 구성된 1~64자 문자열이어야 합니다."
            )
        return None

    def _is_safe_path(self, path: Path) -> bool:
        """
        경로 탈출(Path Traversal) 및 안전성 검증:
        1. base_dir의 하위 경로인지 확인 (is_relative_to).
        2. 심볼릭 링크인 경우 링크 타깃 또한 base_dir 하위인지 확인.
        """
        try:
            resolved_base = self.base_dir.resolve()
            # 대상 경로의 정규화 경로 확인
            resolved_target = path.resolve()
            if not resolved_target.is_relative_to(resolved_base):
                return False

            # 심볼릭 링크 타깃 검증
            if path.is_symlink():
                real_target = Path(os.path.realpath(path))
                if not real_target.is_relative_to(resolved_base):
                    return False

            return True
        except Exception:
            return False

    def validate_schema(self, data: Any) -> Optional[str]:
        """
        작업 JSON 스키마 검증.
        유효하면 None, 실패 시 오류 메시지 반환.
        """
        if not isinstance(data, dict):
            return "오류: 작업 명세는 JSON 객체(dict)여야 합니다."

        missing_fields = []
        type_mismatches = []

        for field, expected_type in REQUIRED_SCHEMA.items():
            if field not in data:
                missing_fields.append(field)
            elif not isinstance(data[field], expected_type):
                type_mismatches.append(
                    f"'{field}' 필드는 {expected_type.__name__} 타입이어야 합니다 (현재: {type(data[field]).__name__})"
                )

        if missing_fields:
            return f"오류: 필수 필드가 누락되었습니다: {', '.join(missing_fields)}"

        if type_mismatches:
            return f"오류: 필드 타입 불일치: {'; '.join(type_mismatches)}"

        # 선택 필드(선택적 계약 필드)가 제공된 경우 타입 검증
        if "expected_artifacts" in data and not isinstance(data["expected_artifacts"], list):
            return "오류: 'expected_artifacts' 필드는 list 타입이어야 합니다."

        if "required_sections" in data and not isinstance(data["required_sections"], list):
            return "오류: 'required_sections' 필드는 list 타입이어야 합니다."

        return None

    def list_pending_tasks(self) -> Dict[str, Any]:
        """
        1. list_pending_tasks:
        inbox/*.json 목록을 id, title, created_at, require_approval, status 요약으로 반환 (오래된 순).
        Google 드라이브 동기화 충돌 사본, 빈 파일, 쓰기 중인 불완전한 JSON은 skipped에 사유와 함께 분리 보고.
        """
        self.ensure_directories()
        tasks = []
        skipped = []

        for json_file in self.inbox_dir.glob("*.json"):
            # 경로 탈출/심볼릭 링크 안전 검사
            if not self._is_safe_path(json_file):
                skipped.append({
                    "file": json_file.name,
                    "reason": "보안 위반: base_dir 외부를 가리키는 경로 또는 심볼릭 링크입니다."
                })
                continue

            # 1. Google Drive 동기화 충돌 사본 패턴 검사
            if GDRIVE_CONFLICT_PATTERN.search(json_file.stem):
                skipped.append({
                    "file": json_file.name,
                    "reason": "Google Drive 동기화 충돌 사본 파일 감지"
                })
                continue

            # 2. 빈 파일 (0 byte) 검사
            try:
                if json_file.stat().st_size == 0:
                    skipped.append({
                        "file": json_file.name,
                        "reason": "불완전한 파일: 파일 크기가 0바이트(빈 파일)입니다."
                    })
                    continue
            except Exception as e:
                skipped.append({
                    "file": json_file.name,
                    "reason": f"파일 상태 확인 실패: {str(e)}"
                })
                continue

            # 3. JSON 파싱 및 스키마 검사
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except json.JSONDecodeError as e:
                skipped.append({
                    "file": json_file.name,
                    "reason": f"쓰기 중이거나 불완전한 JSON (JSONDecodeError: {str(e)})"
                })
                continue
            except Exception as e:
                skipped.append({
                    "file": json_file.name,
                    "reason": f"파일 읽기 오류: {str(e)}"
                })
                continue

            schema_err = self.validate_schema(data)
            if schema_err:
                skipped.append({
                    "file": json_file.name,
                    "reason": f"스키마 검증 실패: {schema_err}"
                })
                continue

            tasks.append({
                "id": data["id"],
                "title": data["title"],
                "created_at": data.get("created_at", ""),
                "require_approval": data.get("require_approval", False),
                "status": data.get("status", "pending"),
                "_file_mtime": json_file.stat().st_mtime,
            })

        # created_at 기준 오름차순 정렬 (오래된 순)
        def sort_key(item: Dict[str, Any]):
            return (item.get("created_at") or "", item.get("_file_mtime", 0))

        tasks.sort(key=sort_key)

        for t in tasks:
            t.pop("_file_mtime", None)

        result: Dict[str, Any] = {
            "success": True,
            "total_pending": len(tasks),
            "tasks": tasks,
        }
        if skipped:
            result["skipped"] = skipped

        return result

    def claim_task(self, task_id: str) -> Dict[str, Any]:
        """
        2. claim_task:
        inbox/에서 해당 JSON을 in_progress/로 원자적으로 이동하고
        status를 "in_progress"로 갱신해 전체 내용을 반환.
        - 파일명과 내부 id 불일치 시 명확한 에러 반환.
        - require_approval=True일 경우 approval_warning 명시.
        """
        self.ensure_directories()
        val_err = self.validate_task_id(task_id)
        if val_err:
            return {"success": False, "error": val_err}

        target_file = self.inbox_dir / f"{task_id}.json"

        # 안전 경로 검증
        if not self._is_safe_path(target_file):
            return {
                "success": False,
                "error": f"보안 위반: 유효하지 않은 파일 경로입니다 ('{task_id}')."
            }

        if not target_file.exists():
            # in_progress에 이미 존재하는지 확인
            in_prog_file = self.in_progress_dir / f"{task_id}.json"
            if in_prog_file.exists():
                return {
                    "success": False,
                    "error": f"작업 '{task_id}'는 이미 처리 중(in_progress)입니다."
                }

            # inbox 내 다른 파일에 내부 id만 task_id인 파일이 있는지 검사 (불일치 감지)
            for other_json in self.inbox_dir.glob("*.json"):
                try:
                    with open(other_json, "r", encoding="utf-8") as f:
                        c = json.load(f)
                        if isinstance(c, dict) and c.get("id") == task_id:
                            return {
                                "success": False,
                                "error": (
                                    f"작업 ID 불일치 오류: 요청된 task_id('{task_id}')를 가진 작업이 "
                                    f"파일명 '{other_json.name}'에 들어있습니다. 파일명은 반드시 '{task_id}.json'이어야 합니다."
                                )
                            }
                except Exception:
                    pass

            return {
                "success": False,
                "error": f"inbox에서 작업 '{task_id}'를 찾을 수 없습니다."
            }

        try:
            with open(target_file, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            return {
                "success": False,
                "error": f"파일 읽기/파싱 실패 ({target_file.name}): {str(e)}"
            }

        # JSON 내부 id와 요청 task_id / 파일명 일치 여부 검증
        internal_id = data.get("id")
        if internal_id != task_id:
            return {
                "success": False,
                "error": (
                    f"작업 ID 불일치 오류: 파일 내부 'id' 필드('{internal_id}')와 "
                    f"요청된 task_id('{task_id}')가 일치하지 않습니다."
                )
            }

        schema_err = self.validate_schema(data)
        if schema_err:
            return {
                "success": False,
                "error": f"작업 스키마 검증 실패: {schema_err}"
            }

        # status 갱신
        data["status"] = "in_progress"
        data["claimed_at"] = get_iso_now()

        # require_approval=true 시 경고 메시지 포함
        if data.get("require_approval") is True:
            data["approval_warning"] = (
                "경고: 이 작업은 require_approval=true 로 지정되었습니다. "
                "외부 전송, 파일 삭제, 시스템 설정 변경 등 되돌리기 어려운 작업은 실행 전 사용자의 사전 승인을 받아야 합니다."
            )

        dest_file = self.in_progress_dir / f"{task_id}.json"
        temp_dest = self.in_progress_dir / f".tmp_{task_id}_{os.getpid()}.json"

        try:
            with open(temp_dest, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            temp_dest.replace(dest_file)
            if target_file.exists():
                target_file.unlink()
        except Exception as e:
            if temp_dest.exists():
                temp_dest.unlink()
            return {
                "success": False,
                "error": f"작업 이동 중 파일 I/O 오류 발생: {str(e)}"
            }

        return {
            "success": True,
            "task": data
        }

    def save_result(
        self,
        task_id: str,
        summary: str,
        body: str,
        artifacts: Optional[List[Any]] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        3. save_result:
        Contract Check(인계 완료 자동 검증)를 수행한 후,
        결과를 outbox/{task_id}_result.md와 outbox/{task_id}_result.json으로 저장하고,
        원본 JSON은 status="done"으로 바꿔 archive/로 이동.
        검증 실패 시 force=False이면 in_progress를 유지하고 구조화된 누락 내역 반환.
        """
        self.ensure_directories()
        val_err = self.validate_task_id(task_id)
        if val_err:
            return {"success": False, "ok": False, "error": val_err}

        if artifacts is None:
            artifacts = []

        task_file = self.in_progress_dir / f"{task_id}.json"
        if not self._is_safe_path(task_file):
            return {"success": False, "ok": False, "error": "보안 위반: 파일 경로가 유효하지 않습니다."}

        if not task_file.exists():
            return {
                "success": False,
                "ok": False,
                "error": f"in_progress에서 작업 '{task_id}'를 찾을 수 없습니다."
            }

        try:
            with open(task_file, "r", encoding="utf-8") as f:
                task_data = json.load(f)
        except Exception as e:
            return {
                "success": False,
                "ok": False,
                "error": f"원본 작업 파일 읽기 실패: {str(e)}"
            }

        # --- 인계 완료 자동 검증 (Contract Check) ---
        missing: Dict[str, Any] = {}

        # 1. 빈 summary / body 검사
        if not summary or not str(summary).strip():
            missing["summary"] = "summary가 비어있거나 공백만 포함되어 있습니다."

        if not body or not str(body).strip():
            missing["body"] = "body가 비어있거나 공백만 포함되어 있습니다."

        # 2. expected_artifacts 누락 검사
        expected_artifacts = task_data.get("expected_artifacts", [])
        if isinstance(expected_artifacts, list) and expected_artifacts:
            str_artifacts = [str(a).strip() for a in artifacts]
            missing_artifacts = [
                req_art for req_art in expected_artifacts
                if str(req_art).strip() not in str_artifacts
            ]
            if missing_artifacts:
                missing["expected_artifacts"] = missing_artifacts

        # 3. required_sections 누락 검사 (summary 또는 body 내 키워드/섹션 포함 여부)
        required_sections = task_data.get("required_sections", [])
        if isinstance(required_sections, list) and required_sections:
            combined_text = f"{summary or ''}\n{body or ''}"
            missing_sections = [
                req_sec for req_sec in required_sections
                if str(req_sec).strip() not in combined_text
            ]
            if missing_sections:
                missing["required_sections"] = missing_sections

        contract_passed = (len(missing) == 0)

        # 실패했고 force=False 인 경우: archive로 이동하지 않고 in_progress 유지
        if not contract_passed and not force:
            return {
                "success": False,
                "ok": False,
                "error": "contract_failed",
                "message": "인계 완료 자동 검증(Contract Check) 실패: 필수 산출물 또는 섹션이 누락되었습니다.",
                "missing": missing,
            }

        contract_check = {
            "passed": contract_passed,
            "missing": missing,
            "forced": bool(force and not contract_passed),
        }

        now_iso = get_iso_now()

        # 1. outbox/{task_id}_result.json
        result_json_path = self.outbox_dir / f"{task_id}_result.json"
        result_data = {
            "task_id": task_id,
            "completed_at": now_iso,
            "summary": summary,
            "body": body,
            "artifacts": artifacts,
            "contract_check": contract_check,
        }

        # 2. outbox/{task_id}_result.md
        result_md_path = self.outbox_dir / f"{task_id}_result.md"
        artifact_lines = [f"- {art}" for art in artifacts] if artifacts else ["- (없음)"]
        artifacts_block = "\n".join(artifact_lines)

        contract_status_str = "통과 (Passed)" if contract_passed else f"강제 통과 (Forced - 누락: {list(missing.keys())})"

        md_content = f"""# 작업 결과 보고서: {task_data.get('title', task_id)}

- **작업 ID**: {task_id}
- **완료 시각**: {now_iso}
- **인계 검증(Contract Check)**: {contract_status_str}
- **요약**: {summary}

---

## 결과 상세

{body}

---

## 산출물 목록 (Artifacts)
{artifacts_block}
"""

        try:
            with open(result_json_path, "w", encoding="utf-8") as f:
                json.dump(result_data, f, ensure_ascii=False, indent=2)

            with open(result_md_path, "w", encoding="utf-8") as f:
                f.write(md_content)
        except Exception as e:
            return {
                "success": False,
                "ok": False,
                "error": f"결과 파일 작성 중 오류 발생: {str(e)}"
            }

        # 3. archive/{task_id}.json
        task_data["status"] = "done"
        task_data["completed_at"] = now_iso
        task_data["contract_check"] = contract_check

        archive_file = self.archive_dir / f"{task_id}.json"
        temp_archive = self.archive_dir / f".tmp_{task_id}_{os.getpid()}.json"
        try:
            with open(temp_archive, "w", encoding="utf-8") as f:
                json.dump(task_data, f, ensure_ascii=False, indent=2)
            temp_archive.replace(archive_file)
            if task_file.exists():
                task_file.unlink()
        except Exception as e:
            if temp_archive.exists():
                temp_archive.unlink()
            return {
                "success": False,
                "ok": False,
                "error": f"archive 이동 중 오류 발생: {str(e)}"
            }

        return {
            "success": True,
            "ok": True,
            "task_id": task_id,
            "message": "작업 결과가 성공적으로 저장되었고 원본이 아카이브되었습니다.",
            "contract_check": contract_check,
            "outbox_files": [result_md_path.name, result_json_path.name],
            "archive_file": archive_file.name,
        }

    def mark_failed(self, task_id: str, error_message: str) -> Dict[str, Any]:
        """
        4. mark_failed:
        원본 JSON에 error와 failed_at을 기록해 status="failed"로 failed/에 이동.
        추가로 failed/{task_id}_error.log 생성.
        """
        self.ensure_directories()
        val_err = self.validate_task_id(task_id)
        if val_err:
            return {"success": False, "error": val_err}

        task_file = self.in_progress_dir / f"{task_id}.json"
        if not task_file.exists():
            task_file = self.inbox_dir / f"{task_id}.json"

        if not self._is_safe_path(task_file):
            return {"success": False, "error": "보안 위반: 파일 경로가 유효하지 않습니다."}

        if not task_file.exists():
            return {
                "success": False,
                "error": f"작업 '{task_id}'를 in_progress 또는 inbox에서 찾을 수 없습니다."
            }

        try:
            with open(task_file, "r", encoding="utf-8") as f:
                task_data = json.load(f)
        except Exception as e:
            task_data = {"id": task_id, "raw_error": str(e)}

        now_iso = get_iso_now()
        task_data["status"] = "failed"
        task_data["error"] = error_message
        task_data["failed_at"] = now_iso

        failed_json_path = self.failed_dir / f"{task_id}.json"
        failed_log_path = self.failed_dir / f"{task_id}_error.log"

        temp_failed = self.failed_dir / f".tmp_{task_id}_{os.getpid()}.json"
        try:
            with open(temp_failed, "w", encoding="utf-8") as f:
                json.dump(task_data, f, ensure_ascii=False, indent=2)
            temp_failed.replace(failed_json_path)

            with open(failed_log_path, "w", encoding="utf-8") as f:
                f.write(f"[{now_iso}] TASK_FAILED: {task_id}\n")
                f.write(f"ERROR: {error_message}\n")

            if task_file.exists():
                task_file.unlink()
        except Exception as e:
            if temp_failed.exists():
                temp_failed.unlink()
            return {
                "success": False,
                "error": f"실패 처리 중 파일 I/O 오류 발생: {str(e)}"
            }

        return {
            "success": True,
            "task_id": task_id,
            "message": "작업이 실패 처리되어 failed/ 폴더로 이동되었습니다.",
            "failed_files": [failed_json_path.name, failed_log_path.name],
        }

    def get_handoff_brief(
        self,
        task_id: str,
        max_chars: int = 800,
    ) -> Dict[str, Any]:
        """
        5. get_handoff_brief:
        LLM 호출 없이 순수 파이썬으로 archive/, outbox/, failed/, in_progress/, inbox/에서 작업을 탐색하여,
        다음 AI에 바로 넘길 최소 핵심만 압축한 JSON + 짧은 Markdown 카드(brief_text, max_chars 이내로 안전 절단)를 반환.
        """
        self.ensure_directories()
        val_err = self.validate_task_id(task_id)
        if val_err:
            return {"success": False, "ok": False, "error": val_err}

        found_task_data = None
        found_status = None
        outbox_result_data = None

        # outbox 결과 파일 확인
        outbox_json = self.outbox_dir / f"{task_id}_result.json"
        if self._is_safe_path(outbox_json) and outbox_json.exists():
            try:
                with open(outbox_json, "r", encoding="utf-8") as f:
                    outbox_result_data = json.load(f)
            except Exception:
                pass

        # archive / failed / in_progress / inbox 순으로 탐색
        search_targets = [
            (self.archive_dir / f"{task_id}.json", "done"),
            (self.failed_dir / f"{task_id}.json", "failed"),
            (self.in_progress_dir / f"{task_id}.json", "in_progress"),
            (self.inbox_dir / f"{task_id}.json", "pending"),
        ]

        for path, default_st in search_targets:
            if self._is_safe_path(path) and path.exists():
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        found_task_data = json.load(f)
                        found_status = found_task_data.get("status", default_st)
                        break
                except Exception:
                    continue

        if not found_task_data and not outbox_result_data:
            return {
                "success": False,
                "ok": False,
                "error": f"작업 '{task_id}'를 큐 디렉터리에서 찾을 수 없습니다."
            }

        task_data = found_task_data or {}
        title = task_data.get("title") or (f"작업 {task_id}")
        status = found_status or task_data.get("status") or ("done" if outbox_result_data else "unknown")

        # summary 추출 및 압축
        raw_summary = ""
        if outbox_result_data and outbox_result_data.get("summary"):
            raw_summary = outbox_result_data.get("summary", "")
        elif task_data.get("summary"):
            raw_summary = task_data.get("summary", "")
        elif task_data.get("goal"):
            raw_summary = task_data.get("goal", "")

        clean_summary = " ".join(str(raw_summary).split()) if raw_summary else "(요약 없음)"
        if len(clean_summary) > 200:
            clean_summary = clean_summary[:197] + "..."

        # artifacts 추출
        artifacts = []
        if outbox_result_data and isinstance(outbox_result_data.get("artifacts"), list):
            artifacts = outbox_result_data["artifacts"]
        elif isinstance(task_data.get("artifacts"), list):
            artifacts = task_data["artifacts"]

        # error 추출
        error = task_data.get("error")

        # contract_check & contract_passed 추출
        contract_check = None
        if outbox_result_data and "contract_check" in outbox_result_data:
            contract_check = outbox_result_data["contract_check"]
        elif "contract_check" in task_data:
            contract_check = task_data["contract_check"]

        contract_passed = None
        if isinstance(contract_check, dict):
            contract_passed = contract_check.get("passed", False)
        elif status == "done":
            contract_passed = True

        # next_ai_prompt 생성 (2~3줄 인계 프롬프트)
        arts_str = ", ".join(str(a) for a in artifacts) if artifacts else "(없음)"
        if status == "done":
            next_ai_prompt = (
                f"작업 '{title}' (ID: {task_id}) 완료됨.\n"
                f"산출물: {arts_str}\n"
                f"위 결과 및 요약을 바탕으로 다음 단계 작업을 이어 진행해 주세요."
            )
        elif status == "failed":
            next_ai_prompt = (
                f"작업 '{title}' (ID: {task_id}) 실행 실패함.\n"
                f"오류 사유: {error or '알 수 없는 오류'}\n"
                f"실패 원인을 점검하고 필요한 수정 또는 재시도를 수행해 주세요."
            )
        elif status == "in_progress":
            next_ai_prompt = (
                f"작업 '{title}' (ID: {task_id}) 현재 실행 중(in_progress)입니다.\n"
                f"중복 실행을 피하고 작업 상태 및 중간 결과를 모니터링해 주세요."
            )
        else:
            next_ai_prompt = (
                f"작업 '{title}' (ID: {task_id}) 현재 {status} 상태입니다.\n"
                f"claim_task를 호출하여 작업을 가져와 진행해 주세요."
            )

        # Markdown brief_text 카드 구성
        contract_disp = (
            "PASS" if contract_passed is True
            else ("FAIL" if contract_passed is False else "N/A")
        )
        brief_lines = [
            f"### [Handoff Brief] {title} ({task_id})",
            f"- **Status**: {status} (Contract: {contract_disp})",
            f"- **Summary**: {clean_summary}",
            f"- **Artifacts**: {arts_str}",
        ]
        if error:
            brief_lines.append(f"- **Error**: {error}")
        brief_lines.append(f"> **Next AI Prompt**:\n> " + next_ai_prompt.replace("\n", "\n> "))

        brief_text = "\n".join(brief_lines)

        # max_chars 이내로 안전 절단
        if len(brief_text) > max_chars:
            brief_text = brief_text[: max_chars - 3] + "..."

        return {
            "success": True,
            "ok": True,
            "id": task_id,
            "title": title,
            "status": status,
            "contract_passed": contract_passed,
            "summary": clean_summary,
            "artifacts": artifacts,
            "error": error,
            "next_ai_prompt": next_ai_prompt,
            "brief_text": brief_text,
        }


# --- 싱글톤 브리지 인스턴스 및 도구 함수 ---
bridge = AIBridge()


def list_pending_tasks() -> str:
    """대기 중인 작업(inbox/*.json) 목록을 조회합니다 (오래된 순)."""
    res = bridge.list_pending_tasks()
    return json.dumps(res, ensure_ascii=False, indent=2)


def claim_task(task_id: str) -> str:
    """inbox의 작업을 가져와 in_progress로 이동하고 status를 'in_progress'로 갱신합니다."""
    res = bridge.claim_task(task_id)
    return json.dumps(res, ensure_ascii=False, indent=2)


def save_result(
    task_id: str,
    summary: str,
    body: str,
    artifacts: Optional[List[str]] = None,
    force: bool = False,
) -> str:
    """
    작업 결과를 Contract Check 후 outbox에 Markdown/JSON으로 저장하고 원본은 archive로 이동합니다.
    검증 실패 시 force=False이면 in_progress를 유지하고 누락 내역을 반환합니다.
    """
    res = bridge.save_result(task_id, summary, body, artifacts or [], force=force)
    return json.dumps(res, ensure_ascii=False, indent=2)


def mark_failed(task_id: str, error_message: str) -> str:
    """작업 실패 사유를 기록하고 failed 폴더로 이동합니다."""
    res = bridge.mark_failed(task_id, error_message)
    return json.dumps(res, ensure_ascii=False, indent=2)


def get_handoff_brief(task_id: str, max_chars: int = 800) -> str:
    """작업 상태와 핵심 결과를 다음 AI에 전달할 최소 토큰 브리핑(JSON + Markdown 카드)으로 조회합니다."""
    res = bridge.get_handoff_brief(task_id, max_chars=max_chars)
    return json.dumps(res, ensure_ascii=False, indent=2)


# FastMCP 등록
try:
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP("ai-bridge")
    mcp.tool()(list_pending_tasks)
    mcp.tool()(claim_task)
    mcp.tool()(save_result)
    mcp.tool()(mark_failed)
    mcp.tool()(get_handoff_brief)
except ImportError:
    mcp = None


def run_stdio_jsonrpc():
    """
    mcp 패키지가 없거나 stdio 기반 직접 통신 시 최소 JSON-RPC 처리 루프.
    initialize, tools/list, tools/call 등을 지원.
    """
    tools_map = {
        "list_pending_tasks": list_pending_tasks,
        "claim_task": claim_task,
        "save_result": save_result,
        "mark_failed": mark_failed,
        "get_handoff_brief": get_handoff_brief,
    }

    tools_definitions = [
        {
            "name": "list_pending_tasks",
            "description": "대기 중인 작업(inbox/*.json) 목록을 조회합니다 (오래된 순).",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "claim_task",
            "description": "inbox의 작업을 가져와 in_progress로 이동하고 status를 'in_progress'로 갱신합니다.",
            "inputSchema": {
                "type": "object",
                "properties": {"task_id": {"type": "string"}},
                "required": ["task_id"],
            },
        },
        {
            "name": "save_result",
            "description": "작업 결과를 outbox에 Markdown/JSON으로 저장하고 원본은 archive로 이동합니다.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "summary": {"type": "string"},
                    "body": {"type": "string"},
                    "artifacts": {"type": "array", "items": {"type": "string"}},
                    "force": {"type": "boolean", "description": "Contract Check 실패 시에도 강제 저장 여부"},
                },
                "required": ["task_id", "summary", "body"],
            },
        },
        {
            "name": "mark_failed",
            "description": "작업 실패 사유를 기록하고 failed 폴더로 이동합니다.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "error_message": {"type": "string"},
                },
                "required": ["task_id", "error_message"],
            },
        },
        {
            "name": "get_handoff_brief",
            "description": "작업 상태와 핵심 결과를 다음 AI에 전달할 최소 토큰 브리핑(JSON + Markdown 카드)으로 조회합니다.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "string"},
                    "max_chars": {"type": "integer", "description": "Markdown 브리핑 카드의 최대 문자 수 (기본 800)"},
                },
                "required": ["task_id"],
            },
        },
    ]

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            req_id = req.get("id")
            method = req.get("method")
            params = req.get("params", {})

            if method == "initialize":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "serverInfo": {"name": "ai-bridge", "version": "0.3.0"},
                        "capabilities": {"tools": {}},
                    },
                }
            elif method == "tools/list":
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"tools": tools_definitions},
                }
            elif method == "tools/call":
                tool_name = params.get("name")
                args = params.get("arguments", {})
                if tool_name in tools_map:
                    raw_result = tools_map[tool_name](**args)
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": raw_result}]
                        },
                    }
                else:
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": f"Tool '{tool_name}' not found"},
                    }
            else:
                resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method '{method}' not found"},
                }

            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except Exception as e:
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {str(e)}"},
            }
            sys.stdout.write(json.dumps(err_resp) + "\n")
            sys.stdout.flush()


def main():
    """콘솔 진입점 (ai-bridge)"""
    if mcp is not None:
        mcp.run()
    else:
        # 공식 mcp 패키지가 없을 때도 표준 JSON-RPC stdio 서버로 완벽 작동
        run_stdio_jsonrpc()


if __name__ == "__main__":
    main()
