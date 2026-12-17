---
name: ai-handoff
description: Standard workflow and protocol for asynchronous AI agent handoffs using taskloom-bridge-mcp.
version: 0.3.0
---

# AI Handoff Protocol & Best Practices

`taskloom-bridge-mcp` (ai-bridge)를 사용하여 서로 다른 AI 에이전트(Claude Code, Google Antigravity, Gemini CLI 등) 간 안전하고 무결성이 보장된 비동기 작업 인계를 수행하는 표준 프로토콜입니다.

---

## 1. 표준 MCP 도구 사용 5단계 순서

에이전트는 작업 큐를 처리할 때 다음 5개 도구를 순서대로 호출합니다:

```
1. list_pending_tasks()
   └─ inbox/ 에서 대기 중인 작업 확인 (오래된 순)
2. claim_task(task_id="...")
   └─ inbox/ -> in_progress/ 로 원자적 이동 및 작업 명세 수신
3. 작업 수행
   └─ steps 및 constraints 준수, required_sections 및 expected_artifacts 충실히 생성
4. save_result(task_id="...", summary="...", body="...", artifacts=[...], force=False)
   └─ Contract Check 자동 검증 통과 시 outbox/ 저장 및 archive/ 이동
   (오류 발생 시: mark_failed(task_id="...", error_message="..."))
5. get_handoff_brief(task_id="...", max_chars=800)
   └─ 다음 AI 또는 사용자에게 전달할 최소 토큰 브리핑 카드 획득
```

---

## 2. 인계 완료 자동 검증 (Contract Check) 실패 시 대응 절차

작업 명세에 `expected_artifacts` 또는 `required_sections`가 지정된 경우, `save_result` 호출 시 Contract Check가 자동 실행됩니다.

검증에 실패하면:
- 상태는 `in_progress/`에 유지되며 아카이브되지 않습니다.
- 응답으로 `{ "ok": false, "error": "contract_failed", "missing": { ... } }` 형태의 구조화된 누락 내역이 반환됩니다.

### 보완 및 재제출 절차:
1. 반환된 `missing.expected_artifacts`에 포함된 파일/산출물이 실제로 생성되었는지 확인하고, 누락된 산출물을 생성하여 `artifacts` 인자에 추가합니다.
2. `missing.required_sections`에 명시된 필수 키워드나 섹션 제목이 `summary` 또는 `body`에 누락되었는지 확인하고, 해당 내용을 보강합니다.
3. 보완된 내용으로 `save_result(...)`를 재호출합니다.
4. 예외적으로 산출물 생성이 불가능하거나 외부 환경 요인으로 누락이 불가피할 때만 `force=True` 옵션을 지정하여 강제 통과 및 아카이브를 수행합니다 (`forced=true`로 감사 기록에 남음).

---

## 3. 사전 승인 필요 (`require_approval=true`) 규칙

작업 명세의 `require_approval` 필드가 `true`인 경우:
- `claim_task` 응답에 `approval_warning`이 포함됩니다.
- 되돌리기 어려운 작업(파일 삭제, 외부 API 발송/결제, 시스템 전역 설정 변경, 메인 브랜치 강제 푸시 등)을 실행하기 전에 **반드시 사용자에게 명시적으로 확인을 요청하고 승인을 얻은 뒤** 실행해야 합니다.

---

## 4. 최소 토큰 브리핑 (`get_handoff_brief`) 활용법

- 작업 완료(`done`) 또는 실패(`failed`) 후, 후속 AI 에이전트(또는 다른 대화 세션)로 컨텍스트를 인계할 때 사용합니다.
- 본문 전체나 긴 로그를 다시 읽어 토큰을 낭비하지 않고, 인계에 필요한 핵심 메타데이터와 2~3줄 인계 프롬프트(`next_ai_prompt`) 및 마크다운 카드(`brief_text`)를 즉시 확보할 수 있습니다.
- 인계 프롬프트를 다음 AI의 입력창에 그대로 붙여넣으면 즉시 안전한 연속 작업이 가능합니다.
