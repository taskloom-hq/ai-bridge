"""
AI Bridge 종합 단위 및 스모크 테스트 (test_bridge.py)
1. 기존 10개 AIBridge 단위 테스트 (유지)
2. 엄격한 task_id 정규식 및 경로 탈출/심볼릭 링크 보안 테스트
3. Google Drive 동기화 충돌 사본 및 불완전 파일 skipped 분리 보고 테스트
4. require_approval=true 시 approval_warning 필드 포함 테스트
5. 파일명 및 내부 id 불일치 시 명확한 에러 반환 테스트
6. sample_task.json 기반 MCP 도구 통신 스모크 테스트 (list -> claim -> save_result -> get_handoff_brief)
7. Contract Check (통과, 실패 시 in_progress 유지 및 missing 반환, force=True 오버라이드)
8. get_handoff_brief 압축 길이(max_chars) 및 핵심 필드 검증
9. templates/*.json 3종 스키마 검증
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# src 디렉터리를 sys.path에 추가
SRC_DIR = Path(__file__).parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_bridge.server import (
    AIBridge,
    REQUIRED_SCHEMA,
    list_pending_tasks,
    claim_task,
    save_result,
    mark_failed,
    get_handoff_brief,
    bridge as global_bridge,
)


class TestAIBridgeCore(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.bridge = AIBridge(base_dir=self.temp_dir)

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _create_sample_task(
        self,
        task_id="task-001",
        created_at="2026-12-17T09:00:00Z",
        folder=None,
        require_approval=False,
    ):
        folder = folder or self.bridge.inbox_dir
        task_data = {
            "id": task_id,
            "title": f"테스트 작업 {task_id}",
            "created_at": created_at,
            "goal": "단위 테스트 통과",
            "steps": ["준비", "실행", "검증"],
            "constraints": ["격리된 환경 유지"],
            "output_format": "markdown",
            "require_approval": require_approval,
            "status": "pending",
        }
        file_path = folder / f"{task_id}.json"
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(task_data, f, ensure_ascii=False, indent=2)
        return task_data, file_path

    # --- 기존 10개 단위 테스트 (유지 및 보강) ---

    def test_directory_auto_creation(self):
        """1. 5개 하위 디렉터리 자동 생성 확인"""
        self.assertTrue(self.bridge.inbox_dir.exists())
        self.assertTrue(self.bridge.in_progress_dir.exists())
        self.assertTrue(self.bridge.outbox_dir.exists())
        self.assertTrue(self.bridge.archive_dir.exists())
        self.assertTrue(self.bridge.failed_dir.exists())

    def test_list_pending_tasks_empty(self):
        """2. 대기 작업이 없을 때 정상 반환 확인"""
        res = self.bridge.list_pending_tasks()
        self.assertTrue(res["success"])
        self.assertEqual(res["total_pending"], 0)
        self.assertEqual(len(res["tasks"]), 0)

    def test_list_pending_tasks_ordering_and_invalid_files(self):
        """3. 작업 정렬(오래된 순) 및 잘못된 JSON 격리 보고 확인"""
        self._create_sample_task("task-late", "2026-12-17T10:00:00Z")
        self._create_sample_task("task-early", "2026-12-17T08:00:00Z")
        self._create_sample_task("task-mid", "2026-12-17T09:00:00Z")

        bad_json = self.bridge.inbox_dir / "broken.json"
        with open(bad_json, "w", encoding="utf-8") as f:
            f.write("{ invalid json")

        res = self.bridge.list_pending_tasks()
        self.assertTrue(res["success"])
        self.assertEqual(res["total_pending"], 3)
        self.assertEqual(res["tasks"][0]["id"], "task-early")
        self.assertEqual(res["tasks"][1]["id"], "task-mid")
        self.assertEqual(res["tasks"][2]["id"], "task-late")

        self.assertIn("skipped", res)
        self.assertTrue(any(s["file"] == "broken.json" for s in res["skipped"]))

    def test_claim_task_success(self):
        """4. inbox -> in_progress 이동 및 status 갱신 확인"""
        self._create_sample_task("task-100")

        res = self.bridge.claim_task("task-100")
        self.assertTrue(res["success"])
        self.assertEqual(res["task"]["id"], "task-100")
        self.assertEqual(res["task"]["status"], "in_progress")
        self.assertIn("claimed_at", res["task"])

        self.assertFalse((self.bridge.inbox_dir / "task-100.json").exists())
        self.assertTrue((self.bridge.in_progress_dir / "task-100.json").exists())

    def test_claim_task_already_in_progress_or_missing(self):
        """5. 중복 claim 및 미존재 작업 처리 확인"""
        res_missing = self.bridge.claim_task("non-existent")
        self.assertFalse(res_missing["success"])
        self.assertIn("찾을 수 없습니다", res_missing["error"])

        self._create_sample_task("task-200")
        self.bridge.claim_task("task-200")

        res_dup = self.bridge.claim_task("task-200")
        self.assertFalse(res_dup["success"])
        self.assertIn("이미 처리 중", res_dup["error"])

    def test_save_result_success(self):
        """6. 결과 저장: outbox에 md/json 생성, 원본 archive 이동 및 status=done 확인"""
        self._create_sample_task("task-300")
        self.bridge.claim_task("task-300")

        res = self.bridge.save_result(
            task_id="task-300",
            summary="성공적인 실행 결과 요약",
            body="세부 결과 내용 및 통계 수치",
            artifacts=["result_table.csv", "chart.png"],
        )
        self.assertTrue(res["success"])

        out_md = self.bridge.outbox_dir / "task-300_result.md"
        out_json = self.bridge.outbox_dir / "task-300_result.json"
        self.assertTrue(out_md.exists())
        self.assertTrue(out_json.exists())

        with open(out_json, "r", encoding="utf-8") as f:
            jdata = json.load(f)
            self.assertEqual(jdata["task_id"], "task-300")
            self.assertEqual(jdata["summary"], "성공적인 실행 결과 요약")
            self.assertEqual(len(jdata["artifacts"]), 2)

        with open(out_md, "r", encoding="utf-8") as f:
            md_text = f.read()
            self.assertIn("성공적인 실행 결과 요약", md_text)
            self.assertIn("result_table.csv", md_text)

        self.assertFalse((self.bridge.in_progress_dir / "task-300.json").exists())
        archive_file = self.bridge.archive_dir / "task-300.json"
        self.assertTrue(archive_file.exists())

        with open(archive_file, "r", encoding="utf-8") as f:
            archived_data = json.load(f)
            self.assertEqual(archived_data["status"], "done")
            self.assertIn("completed_at", archived_data)

    def test_save_result_not_in_progress(self):
        """7. in_progress에 없는 작업 save_result 호출 시 오류 반환"""
        res = self.bridge.save_result("not-claimed", "요약", "본문")
        self.assertFalse(res["success"])
        self.assertIn("찾을 수 없습니다", res["error"])

    def test_mark_failed_success(self):
        """8. 작업 실패 처리: failed/로 이동, status=failed, error 로그 생성 확인"""
        self._create_sample_task("task-400")
        self.bridge.claim_task("task-400")

        res = self.bridge.mark_failed("task-400", "외부 API 시간 초과")
        self.assertTrue(res["success"])

        self.assertFalse((self.bridge.in_progress_dir / "task-400.json").exists())

        failed_json = self.bridge.failed_dir / "task-400.json"
        failed_log = self.bridge.failed_dir / "task-400_error.log"
        self.assertTrue(failed_json.exists())
        self.assertTrue(failed_log.exists())

        with open(failed_json, "r", encoding="utf-8") as f:
            fdata = json.load(f)
            self.assertEqual(fdata["status"], "failed")
            self.assertEqual(fdata["error"], "외부 API 시간 초과")
            self.assertIn("failed_at", fdata)

        with open(failed_log, "r", encoding="utf-8") as f:
            log_text = f.read()
            self.assertIn("TASK_FAILED: task-400", log_text)
            self.assertIn("외부 API 시간 초과", log_text)

    def test_path_traversal_prevention(self):
        """9. 경로 탈출(Path Traversal) 공격 시도 차단 검증"""
        malicious_ids = [
            "../../etc/passwd",
            "..\\..\\windows\\system32",
            "task/../../secret",
            "/absolute/path",
            "C:\\root",
            "task.id.with.dot",  # 마침표도 불허
        ]
        for bad_id in malicious_ids:
            res_claim = self.bridge.claim_task(bad_id)
            self.assertFalse(res_claim["success"])
            self.assertIn("유효하지 않은 task_id", res_claim["error"])

            res_save = self.bridge.save_result(bad_id, "s", "b")
            self.assertFalse(res_save["success"])
            self.assertIn("유효하지 않은 task_id", res_save["error"])

            res_fail = self.bridge.mark_failed(bad_id, "e")
            self.assertFalse(res_fail["success"])
            self.assertIn("유효하지 않은 task_id", res_fail["error"])

    def test_schema_validation(self):
        """10. 필수 필드 누락 및 잘못된 타입 감지 검증"""
        incomplete_task = {
            "id": "bad-task-1",
            "title": "필수 필드 누락 작업",
            "created_at": "2026-12-17T09:00:00Z",
            "goal": "스키마 검증",
            "constraints": [],
            "output_format": "markdown",
            "require_approval": False,
            "status": "pending",
        }
        with open(self.bridge.inbox_dir / "bad-task-1.json", "w", encoding="utf-8") as f:
            json.dump(incomplete_task, f)

        list_res = self.bridge.list_pending_tasks()
        self.assertEqual(list_res["total_pending"], 0)
        self.assertEqual(len(list_res["skipped"]), 1)
        self.assertIn("steps", list_res["skipped"][0]["reason"])

        claim_res = self.bridge.claim_task("bad-task-1")
        self.assertFalse(claim_res["success"])
        self.assertIn("스키마 검증 실패", claim_res["error"])

    # --- 2차 보강 신규 테스트 (11~15) ---

    def test_strict_task_id_regex(self):
        """11. task_id 정규식 ^[a-zA-Z0-9_-]{1,64}$ 엄격 검증"""
        valid_ids = ["a", "Task_001", "20261217-001", "A" * 64]
        for vid in valid_ids:
            self.assertIsNone(self.bridge.validate_task_id(vid))

        invalid_ids = [
            "",                      # 빈 문자열
            "A" * 65,                # 64자 초과
            "task.001",              # 점(.) 포함
            "task 001",              # 공백 포함
            "task@001",              # 특수문자
            "task#001",
            "한글태스크",             # 한글 불허
        ]
        for iid in invalid_ids:
            self.assertIsNotNone(self.bridge.validate_task_id(iid))

    def test_approval_warning_on_claim(self):
        """12. require_approval=True 시 claim_task 반환값에 approval_warning 포함 검증"""
        # require_approval = True
        self._create_sample_task("task-appr", require_approval=True)
        res_appr = self.bridge.claim_task("task-appr")
        self.assertTrue(res_appr["success"])
        self.assertIn("approval_warning", res_appr["task"])
        self.assertIn("require_approval=true", res_appr["task"]["approval_warning"])

        # require_approval = False
        self._create_sample_task("task-noappr", require_approval=False)
        res_noappr = self.bridge.claim_task("task-noappr")
        self.assertTrue(res_noappr["success"])
        self.assertNotIn("approval_warning", res_noappr["task"])

    def test_gdrive_conflict_and_empty_file_skipped(self):
        """13. Google Drive 충돌 사본 및 빈 파일이 skipped에 분리 보고되는지 검증"""
        # 정상 파일
        self._create_sample_task("normal-task")

        # 충돌 사본 패턴 1: "task-001 (1).json"
        c1 = self.bridge.inbox_dir / "task-001 (1).json"
        with open(c1, "w", encoding="utf-8") as f:
            f.write("{}")

        # 충돌 사본 패턴 2: "conflicted copy.json"
        c2 = self.bridge.inbox_dir / "my_task conflicted copy.json"
        with open(c2, "w", encoding="utf-8") as f:
            f.write("{}")

        # 쓰기 중인 0바이트 빈 파일
        empty_file = self.bridge.inbox_dir / "syncing_empty.json"
        empty_file.touch()

        res = self.bridge.list_pending_tasks()
        self.assertTrue(res["success"])
        self.assertEqual(res["total_pending"], 1)
        self.assertEqual(res["tasks"][0]["id"], "normal-task")

        self.assertIn("skipped", res)
        skipped_files = [s["file"] for s in res["skipped"]]
        self.assertIn("task-001 (1).json", skipped_files)
        self.assertIn("my_task conflicted copy.json", skipped_files)
        self.assertIn("syncing_empty.json", skipped_files)

    def test_task_id_mismatch_error(self):
        """14. claim_task 시 파일명과 JSON 내부 id 불일치 시 명확한 에러 반환 검증"""
        # 파일명은 'mismatch-file.json'인데 내부 id는 'real-id-999'
        mismatch_data = {
            "id": "real-id-999",
            "title": "불일치 테스트",
            "created_at": "2026-12-17T09:00:00Z",
            "goal": "불일치 감지",
            "steps": ["스텝"],
            "constraints": [],
            "output_format": "markdown",
            "require_approval": False,
            "status": "pending",
        }
        with open(self.bridge.inbox_dir / "mismatch-file.json", "w", encoding="utf-8") as f:
            json.dump(mismatch_data, f)

        # 1. 파일명으로 claim_task 요청 -> 내부 id와 불일치 에러
        res1 = self.bridge.claim_task("mismatch-file")
        self.assertFalse(res1["success"])
        self.assertIn("작업 ID 불일치 오류", res1["error"])

        # 2. 내부 id로 claim_task 요청 -> 파일명이 mismatch-file.json이므로 불일치 에러
        res2 = self.bridge.claim_task("real-id-999")
        self.assertFalse(res2["success"])
        self.assertIn("작업 ID 불일치 오류", res2["error"])

    def test_safe_path_relative_to_base(self):
        """15. is_relative_to 기반 base_dir 외부 경로 차단 검증"""
        outside_path = Path(tempfile.gettempdir()) / "outside_task.json"
        self.assertFalse(self.bridge._is_safe_path(outside_path))

        inside_path = self.bridge.inbox_dir / "task-inside.json"
        self.assertTrue(self.bridge._is_safe_path(inside_path))

    # --- v0.3.0 신규 기능 테스트 (16~20) ---

    def test_contract_check_passed_success(self):
        """16. Contract Check 통과 시 정상 outbox 저장 및 archive 이동 검증"""
        task_data, _ = self._create_sample_task("task-contract-pass")
        task_data["expected_artifacts"] = ["report.md", "data.csv"]
        task_data["required_sections"] = ["개요", "결론"]
        with open(self.bridge.inbox_dir / "task-contract-pass.json", "w", encoding="utf-8") as f:
            json.dump(task_data, f)

        self.bridge.claim_task("task-contract-pass")

        res = self.bridge.save_result(
            task_id="task-contract-pass",
            summary="작업 개요 및 성공적인 수행 결과",
            body="세부 내용과 최종 결론 도출",
            artifacts=["report.md", "data.csv", "extra.log"],
            force=False,
        )
        self.assertTrue(res["success"])
        self.assertTrue(res["ok"])
        self.assertTrue(res["contract_check"]["passed"])
        self.assertFalse(res["contract_check"]["forced"])
        self.assertEqual(len(res["contract_check"]["missing"]), 0)

        # in_progress 제거 및 archive 보관 확인
        self.assertFalse((self.bridge.in_progress_dir / "task-contract-pass.json").exists())
        self.assertTrue((self.bridge.archive_dir / "task-contract-pass.json").exists())
        self.assertTrue((self.bridge.outbox_dir / "task-contract-pass_result.json").exists())

    def test_contract_check_failed_in_progress_maintained(self):
        """17. Contract Check 실패 시 in_progress 유지 및 구조화된 누락 내역 반환 검증"""
        task_data, _ = self._create_sample_task("task-contract-fail")
        task_data["expected_artifacts"] = ["must_exist.pdf"]
        task_data["required_sections"] = ["보안 점검 결과"]
        with open(self.bridge.inbox_dir / "task-contract-fail.json", "w", encoding="utf-8") as f:
            json.dump(task_data, f)

        self.bridge.claim_task("task-contract-fail")

        # 누락 상태로 save_result 호출 (force=False)
        res = self.bridge.save_result(
            task_id="task-contract-fail",
            summary="요약만 있고 필수 섹션 및 산출물 누락",
            body="일반 본문 내용만 작성됨",
            artifacts=["other.txt"],
            force=False,
        )
        self.assertFalse(res["success"])
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "contract_failed")
        self.assertIn("missing", res)
        self.assertIn("expected_artifacts", res["missing"])
        self.assertIn("must_exist.pdf", res["missing"]["expected_artifacts"])
        self.assertIn("required_sections", res["missing"])
        self.assertIn("보안 점검 결과", res["missing"]["required_sections"])

        # 파일이 archive로 가지 않고 in_progress에 그대로 남아있는지 검증
        self.assertTrue((self.bridge.in_progress_dir / "task-contract-fail.json").exists())
        self.assertFalse((self.bridge.archive_dir / "task-contract-fail.json").exists())
        self.assertFalse((self.bridge.outbox_dir / "task-contract-fail_result.json").exists())

    def test_contract_check_forced_override(self):
        """18. force=True 시 누락이 있어도 forced=true 기록 후 정상 outbox 저장 및 archive 이동 검증"""
        task_data, _ = self._create_sample_task("task-contract-force")
        task_data["expected_artifacts"] = ["missing_file.bin"]
        with open(self.bridge.inbox_dir / "task-contract-force.json", "w", encoding="utf-8") as f:
            json.dump(task_data, f)

        self.bridge.claim_task("task-contract-force")

        res = self.bridge.save_result(
            task_id="task-contract-force",
            summary="강제 통과 요약",
            body="강제 통과 본문",
            artifacts=[],
            force=True,
        )
        self.assertTrue(res["success"])
        self.assertTrue(res["ok"])
        self.assertFalse(res["contract_check"]["passed"])
        self.assertTrue(res["contract_check"]["forced"])
        self.assertIn("missing_file.bin", res["contract_check"]["missing"]["expected_artifacts"])

        self.assertFalse((self.bridge.in_progress_dir / "task-contract-force.json").exists())
        self.assertTrue((self.bridge.archive_dir / "task-contract-force.json").exists())
        self.assertTrue((self.bridge.outbox_dir / "task-contract-force_result.json").exists())

    def test_get_handoff_brief_compression_and_fields(self):
        """19. get_handoff_brief 최소 토큰 브리핑 및 max_chars 안전 절단 검증"""
        task_data, _ = self._create_sample_task("task-brief-test")
        self.bridge.claim_task("task-brief-test")
        self.bridge.save_result(
            task_id="task-brief-test",
            summary="이것은 아주 상세하고 긴 결과 요약으로 다음 AI 에이전트에 압축 전달되어야 하는 내용입니다. " * 5,
            body="상세 본문 로그...",
            artifacts=["result.csv"],
        )

        # 1. max_chars 기본값(800) 조회
        res = self.bridge.get_handoff_brief("task-brief-test", max_chars=800)
        self.assertTrue(res["success"])
        self.assertTrue(res["ok"])
        self.assertEqual(res["id"], "task-brief-test")
        self.assertEqual(res["status"], "done")
        self.assertTrue(res["contract_passed"])
        self.assertIn("result.csv", res["artifacts"])
        self.assertIsNone(res["error"])
        self.assertIn("Next AI Prompt", res["brief_text"])
        self.assertLessEqual(len(res["brief_text"]), 800)

        # 2. max_chars 작은 값(150) 지정 시 안전 절단 검증
        res_short = self.bridge.get_handoff_brief("task-brief-test", max_chars=150)
        self.assertTrue(res_short["success"])
        self.assertLessEqual(len(res_short["brief_text"]), 150)
        self.assertTrue(res_short["brief_text"].endswith("..."))

    def test_templates_schema_validation(self):
        """20. templates/*.json 3종 모두 표준 스키마 및 선택 계약 필드 유효성 검증"""
        templates_dir = Path(__file__).parent / "templates"
        self.assertTrue(templates_dir.exists(), "templates 폴더가 존재해야 합니다.")

        template_files = list(templates_dir.glob("*.json"))
        self.assertGreaterEqual(len(template_files), 3, "최소 3개 이상의 템플릿 파일이 있어야 합니다.")

        expected_templates = [
            "code_review.json",
            "research_digest.json",
            "refactor_safe.json",
        ]
        file_names = [tf.name for tf in template_files]
        for exp in expected_templates:
            self.assertIn(exp, file_names, f"템플릿 {exp} 파일이 누락되었습니다.")

        for tf in template_files:
            with open(tf, "r", encoding="utf-8") as f:
                data = json.load(f)
            err = self.bridge.validate_schema(data)
            self.assertIsNone(err, f"템플릿 {tf.name} 스키마 검증 실패: {err}")


class TestMCPSmokeWorkflow(unittest.TestCase):
    """sample_task.json을 활용한 MCP 도구 호출 및 End-to-End 스모크 테스트"""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.orig_bridge_dir = os.environ.get("AI_BRIDGE_DIR")
        os.environ["AI_BRIDGE_DIR"] = self.temp_dir

        # 전역 bridge 인스턴스를 임시 디렉터리로 갱신
        global_bridge.base_dir = Path(self.temp_dir).resolve()
        global_bridge.inbox_dir = global_bridge.base_dir / "inbox"
        global_bridge.in_progress_dir = global_bridge.base_dir / "in_progress"
        global_bridge.outbox_dir = global_bridge.base_dir / "outbox"
        global_bridge.archive_dir = global_bridge.base_dir / "archive"
        global_bridge.failed_dir = global_bridge.base_dir / "failed"
        global_bridge.ensure_directories()

    def tearDown(self):
        if self.orig_bridge_dir is not None:
            os.environ["AI_BRIDGE_DIR"] = self.orig_bridge_dir
        else:
            os.environ.pop("AI_BRIDGE_DIR", None)
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_e2e_smoke_workflow_with_sample_task(self):
        """sample_task.json으로 list_pending_tasks -> claim_task -> save_result 전 과정 검증"""
        sample_src = Path(__file__).parent / "sample_task.json"
        self.assertTrue(sample_src.exists(), "sample_task.json이 존재해야 합니다.")

        with open(sample_src, "r", encoding="utf-8") as f:
            sample_data = json.load(f)

        task_id = sample_data["id"]
        inbox_target = global_bridge.inbox_dir / f"{task_id}.json"
        shutil.copy(sample_src, inbox_target)

        # 1. list_pending_tasks 도구 호출
        list_raw = list_pending_tasks()
        list_res = json.loads(list_raw)
        self.assertTrue(list_res["success"])
        self.assertEqual(list_res["total_pending"], 1)
        self.assertEqual(list_res["tasks"][0]["id"], task_id)

        # 2. claim_task 도구 호출
        claim_raw = claim_task(task_id)
        claim_res = json.loads(claim_raw)
        self.assertTrue(claim_res["success"])
        self.assertEqual(claim_res["task"]["status"], "in_progress")
        self.assertTrue((global_bridge.in_progress_dir / f"{task_id}.json").exists())
        self.assertFalse((global_bridge.inbox_dir / f"{task_id}.json").exists())

        # 3. save_result 도구 호출
        save_raw = save_result(
            task_id=task_id,
            summary="스모크 테스트 요약 완료",
            body="주간 데이터 분석 결과 수치 및 세부 마크다운 본문",
            artifacts=["report.md", "chart.png"],
        )
        save_res = json.loads(save_raw)
        self.assertTrue(save_res["success"])

        # outbox 및 archive 파일 검증
        self.assertTrue((global_bridge.outbox_dir / f"{task_id}_result.md").exists())
        self.assertTrue((global_bridge.outbox_dir / f"{task_id}_result.json").exists())
        self.assertTrue((global_bridge.archive_dir / f"{task_id}.json").exists())
        self.assertFalse((global_bridge.in_progress_dir / f"{task_id}.json").exists())

        # 아카이브된 원본 상태 검증
        with open(global_bridge.archive_dir / f"{task_id}.json", "r", encoding="utf-8") as f:
            archived = json.load(f)
            self.assertEqual(archived["status"], "done")
            self.assertIn("completed_at", archived)

        # 4. get_handoff_brief 도구 호출 (최소 토큰 브리핑)
        brief_raw = get_handoff_brief(task_id, max_chars=800)
        brief_res = json.loads(brief_raw)
        self.assertTrue(brief_res["success"])
        self.assertEqual(brief_res["id"], task_id)
        self.assertEqual(brief_res["status"], "done")
        self.assertIn("report.md", brief_res["artifacts"])
        self.assertIn("Next AI Prompt", brief_res["brief_text"])


if __name__ == "__main__":
    unittest.main()
