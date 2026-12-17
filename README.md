<!-- mcp-name: io.github.taskloom-hq/ai-bridge -->

# AI Bridge (`taskloom-bridge-mcp`)

외부에서 생성된 작업 명세(JSON)를 로컬 폴더(Google 드라이브 동기화 폴더 포함)에서 읽어 안티그래비티(Antigravity)가 안전하게 처리하고 결과를 남기는 경량 MCP 서버입니다.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python Version](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![PyPI](https://img.shields.io/badge/PyPI-taskloom--bridge--mcp-blue)](https://pypi.org/project/taskloom-bridge-mcp/)

---

## 1. 주요 기능 및 아키텍처

- **안전한 작업 큐 관리**: `inbox/` → `in_progress/` → `outbox/` / `archive/` (또는 `failed/`) 상태 전이.
- **Google 드라이브 동기화 완충**: 동기화 충돌 사본(`" (1).json"`, `"conflicted copy"` 등) 및 쓰기 중인 불완전한 파일(0 byte, JSONDecodeError)을 감지하여 중단 없이 `skipped` 필드로 분리 보고.
- **철저한 보안**:
  - `task_id` 정규식 `^[a-zA-Z0-9_-]{1,64}$` 엄격 검증.
  - 모든 파일 I/O 전 `Path.resolve().is_relative_to(base_dir.resolve())` 검사 및 루트 외부 가리키는 심볼릭 링크 원천 차단.
  - 작업 파일명과 JSON 내부 `id` 불일치 시 명확한 에러 반환.
  - `require_approval=true` 명세 작업 claim 시 `approval_warning` 필드 자동 부여.
- **표준 Python 패키징**: PyPI 패키지명 `taskloom-bridge-mcp`, 콘솔 명령 `ai-bridge`, import 경로 `ai_bridge`.

> [!NOTE]
> **운영 한계**: 로컬 MCP 에이전트끼리는 자동 연결되지만, 개인용 Gemini 웹/앱 채팅과는 작업 JSON을 `inbox/`에 넣는 반자동 핸드오프 구조입니다.

---

## 2. 디렉터리 구조

루트 경로는 환경변수 `AI_BRIDGE_DIR` (기본값: `./ai-bridge`)로 설정하며, 실행 시 5개 폴더가 자동 생성됩니다.

```
ai-bridge/
├── inbox/         # 처리 대기 중인 새 작업 JSON
├── in_progress/   # 현재 처리 중인 작업 JSON (claim 완료)
├── outbox/        # 완료된 작업 결과 ({task_id}_result.md, {task_id}_result.json)
├── archive/       # 처리가 끝난 원본 작업 JSON (status: done)
└── failed/        # 실패한 작업 JSON (status: failed) 및 오류 로그 (.log)
```

---

## 3. 제공 MCP 도구 (4개)

1. **`list_pending_tasks()`**: `inbox/*.json`을 오래된 순으로 정렬 요약 반환 (`skipped` 파일 별도 분리).
2. **`claim_task(task_id)`**: `inbox/`에서 `in_progress/`로 원자적 이동 (`require_approval=true` 시 `approval_warning` 포함).
3. **`save_result(task_id, summary, body, artifacts=[])`**: `outbox/`에 마크다운/JSON 결과 저장 및 `archive/` 이동.
4. **`mark_failed(task_id, error_message)`**: 실패 사유 기록 후 `failed/` 폴더로 이동 및 로그 생성.

---

## 4. 설치 및 실행 방법

### 로컬 개발 모드 설치
```bash
# 저장소 루트에서
pip install -e .
ai-bridge
```

### uvx를 통한 실행
```bash
uvx --from taskloom-bridge-mcp ai-bridge
```

---

## 5. 안티그래비티 (Antigravity) MCP 등록

안티그래비티 설정 파일(`mcp_config.json` 등)에 아래와 같이 등록합니다.

### A. uvx 실행 방식 (권장)
```json
{
  "mcpServers": {
    "ai-bridge": {
      "command": "uvx",
      "args": [
        "--from",
        "taskloom-bridge-mcp",
        "ai-bridge"
      ],
      "env": {
        "AI_BRIDGE_DIR": "C:/Users/User/Google Drive/ai-bridge"
      }
    }
  }
}
```

### B. 로컬 Python 실행 방식
```json
{
  "mcpServers": {
    "ai-bridge": {
      "command": "python",
      "args": [
        "-m", "ai_bridge.server"
      ],
      "env": {
        "AI_BRIDGE_DIR": "C:/Users/User/projects/간단/ai-bridge"
      }
    }
  }
}
```

---

## 6. PyPI 배포 절차

```bash
# 1. 빌드 도구 설치
pip install build twine

# 2. 패키지 빌드 (sdist 및 wheel 생성)
python -m build

# 3. TestPyPI 또는 정식 PyPI 업로드
twine upload dist/*
```

---

## 7. Official MCP Registry 등록 절차

저장소 루트의 [`server.json`](file:///c:/Users/User/projects/간단/server.json) 메타데이터(`io.github.taskloom-hq/ai-bridge`)를 사용하여 등록합니다.

- Model Context Protocol 공식 레지스트리([modelcontextprotocol/registry](https://github.com/modelcontextprotocol/registry))에 PR을 제출하거나 `mcp-publisher` 도구를 통해 발행합니다.

---

## 8. 테스트 실행

```bash
python test_bridge.py -v
```
