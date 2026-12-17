<!-- mcp-name: io.github.taskloom-hq/ai-bridge -->

# AI Bridge (`taskloom-bridge-mcp`)

외부에서 생성된 작업 명세(JSON)를 로컬 폴더(Google 드라이브 동기화 폴더 포함)에서 읽어 안티그래비티(Antigravity), Claude Code 등 다양한 AI 에이전트가 안전하게 협업·인계하고 결과를 남기는 파일 큐 기반 경량 MCP 브리지입니다.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python Version](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![PyPI](https://img.shields.io/badge/PyPI-taskloom--bridge--mcp-blue)](https://pypi.org/project/taskloom-bridge-mcp/)

---

## 1. 핵심 차별점 (v0.3.0)

1. **인계 완료 자동 검증 (Contract Check)**:
   - 작업 명세에 `expected_artifacts`(필수 산출물 파일) 또는 `required_sections`(요약/본문 필수 섹션)를 지정할 수 있습니다.
   - `save_result` 실행 시 누락된 항목이 있으면 `archive/`로 이동하지 않고 `in_progress/`에 안전하게 대기시키며, 누락 내역(`missing`)을 구조화하여 즉시 반환합니다. (불가피할 경우 `force=True`로 강제 오버라이드 및 감사 기록 가능)
2. **최소 토큰 브리핑 (`get_handoff_brief`)**:
   - LLM 호출 없이 순수 로컬 파이썬으로 완료·실패·진행 중인 작업을 검색하여, 다음 AI 에이전트에 바로 붙여 넣을 수 있는 최소 핵심 메타데이터 + 2~3줄 인계 프롬프트 + Markdown 카드를 `max_chars` 이내로 압축 제공합니다.
3. **MCP 도구 + 인계 스킬 (`SKILL.md`) + 실전 템플릿 3종 결합**:
   - 표준 프로토콜 스킬([skills/ai-handoff/SKILL.md](file:///c:/Users/User/projects/간단/skills/ai-handoff/SKILL.md))과 검증된 템플릿 3종(`code_review.json`, `research_digest.json`, `refactor_safe.json`)을 즉시 실무에 투입할 수 있습니다.
4. **Google 드라이브 동기화 완충 & 제로 LLM 폴링**:
   - 충돌 사본(`" (1).json"`) 및 불완전 파일(0 byte, 파싱 에러)을 중단 없이 격리 보고하며, 파일 시스템 기반으로 동작하여 토큰 소모 없는 안전한 비동기 작업 큐를 보장합니다.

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

## 3. 제공 MCP 도구 (5개)

1. **`list_pending_tasks()`**: `inbox/*.json`을 오래된 순으로 정렬 요약 반환 (`skipped` 파일 별도 분리).
2. **`claim_task(task_id)`**: `inbox/`에서 `in_progress/`로 원자적 이동 (`require_approval=true` 시 `approval_warning` 포함).
3. **`save_result(task_id, summary, body, artifacts=[], force=False)`**: Contract Check 자동 검증 후 `outbox/`에 마크다운/JSON 결과 저장 및 `archive/` 이동. 실패 시 `in_progress` 유지 및 누락 항목 반환.
4. **`mark_failed(task_id, error_message)`**: 실패 사유 기록 후 `failed/` 폴더로 이동 및 로그 생성.
5. **`get_handoff_brief(task_id, max_chars=800)`**: 작업 완료/실패 후 다음 AI 에이전트에 인계할 최소 토큰 브리핑 카드 및 2~3줄 인계 프롬프트 반환.

---

## 4. MCP + 인계 스킬 및 실전 템플릿 사용법

### 1) 인계 스킬 활용 (`skills/ai-handoff/SKILL.md`)
에이전트가 작업을 처리할 때 `list_pending_tasks` → `claim_task` → 실행 → `save_result` → `get_handoff_brief` 순서로 안전하게 작업을 수행하고 인계할 수 있도록 안내합니다.

### 2) 실전 템플릿 3종 (`templates/`)
- **[`code_review.json`](file:///c:/Users/User/projects/간단/templates/code_review.json)**: 코드 품질 및 보안 취약점 점검용 템플릿 (`expected_artifacts: ["review_report.md", "diff_patch.diff"]` 포함)
- **[`research_digest.json`](file:///c:/Users/User/projects/간단/templates/research_digest.json)**: 기술 트렌드 다이제스트 요약용 템플릿 (`required_sections: ["주요 발견점", "기술적 파급효과", "권장 실행 계획"]` 포함)
- **[`refactor_safe.json`](file:///c:/Users/User/projects/간단/templates/refactor_safe.json)**: 안전한 리팩토링 및 롤백 계획 수립 템플릿 (`require_approval: true` 및 산출물·섹션 검증 포함)

사용 예시:
```bash
# 템플릿을 복사하여 inbox에 넣고 작업 시작
cp templates/code_review.json ai-bridge/inbox/task-20261217-01.json
```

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
