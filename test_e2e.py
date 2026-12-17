import subprocess
import json
import shutil
import os
import sys

# Ensure UTF-8 output
sys.stdout.reconfigure(encoding='utf-8')

AI_BRIDGE_DIR = os.path.abspath("./ai-bridge")
os.environ["AI_BRIDGE_DIR"] = AI_BRIDGE_DIR
os.environ["PYTHONPATH"] = os.path.abspath("./src")

print("=== 1. MCP 도구 로드 검증 (tools/list) ===")
proc = subprocess.Popen(
    [sys.executable, "-m", "ai_bridge.server"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    encoding="utf-8"
)

def send_rpc(req):
    proc.stdin.write(json.dumps(req) + "\n")
    proc.stdin.flush()
    while True:
        line = proc.stdout.readline()
        if not line:
            return None
        line = line.strip()
        if line:
            try:
                return json.loads(line)
            except:
                pass

# Initialize
res_init = send_rpc({
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "e2e-tester", "version": "1.0"}
    }
})
print(f"Server Info: {res_init.get('result', {}).get('serverInfo')}")

# Tools list
res_tools = send_rpc({
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/list",
    "params": {}
})
tools = res_tools.get("result", {}).get("tools", [])
print(f"로드된 도구 개수: {len(tools)}개")
for t in tools:
    print(f" - {t['name']}: {t.get('description', '').splitlines()[0]}")

print("\n=== 2. templates/code_review.json -> ai-bridge/inbox/ 복사 ===")
inbox_dir = os.path.join(AI_BRIDGE_DIR, "inbox")
os.makedirs(inbox_dir, exist_ok=True)

with open("templates/code_review.json", "r", encoding="utf-8") as f:
    sample_data = json.load(f)
task_id = sample_data["id"]

# 파일명은 반드시 <task_id>.json 이어야 함
dest_file = os.path.join(inbox_dir, f"{task_id}.json")
shutil.copyfile("templates/code_review.json", dest_file)
# 혹시 이전에 잘못 복사된 파일 제거
if os.path.exists(os.path.join(inbox_dir, "code_review.json")):
    os.remove(os.path.join(inbox_dir, "code_review.json"))

print(f"복사 완료: {dest_file}")
print(f"대상 작업 ID: {task_id}")
print(f"요구 산출물(expected_artifacts): {sample_data.get('expected_artifacts')}")
print(f"요구 섹션(required_sections): {sample_data.get('required_sections')}")

print("\n=== 3. list_pending_tasks & claim_task 호출 ===")
res_list = send_rpc({
    "jsonrpc": "2.0",
    "id": 3,
    "method": "tools/call",
    "params": {
        "name": "list_pending_tasks",
        "arguments": {}
    }
})
content = res_list.get("result", {}).get("content", [{}])[0].get("text", "")
print(f"list_pending_tasks 응답:\n{content}")

res_claim = send_rpc({
    "jsonrpc": "2.0",
    "id": 4,
    "method": "tools/call",
    "params": {
        "name": "claim_task",
        "arguments": {"task_id": task_id}
    }
})
claim_content = res_claim.get("result", {}).get("content", [{}])[0].get("text", "")
print(f"claim_task 응답:\n{claim_content}")

print("\n=== 4. Contract Check 실패 테스트 (required_sections & expected_artifacts 누락) ===")
# 일부러 산출물과 섹션을 누락하고 호출
res_save_fail = send_rpc({
    "jsonrpc": "2.0",
    "id": 5,
    "method": "tools/call",
    "params": {
        "name": "save_result",
        "arguments": {
            "task_id": task_id,
            "summary": "단순 코드 리뷰 요약입니다.",
            "body": "코드 리뷰를 마쳤습니다. 이상 없습니다.",
            "artifacts": [] # 누락: expected_artifacts 누락 및 required_sections 누락
        }
    }
})
fail_content = res_save_fail.get("result", {}).get("content", [{}])[0].get("text", "")
print(f"save_result 차단 응답:\n{fail_content}")

# in_progress 폴더 확인 (archive로 이동하지 않았는지)
in_progress_path = os.path.join(AI_BRIDGE_DIR, "in_progress", f"{task_id}.json")
print(f"in_progress 파일 유지 여부: {os.path.exists(in_progress_path)}")

print("\n=== 5. Contract Check 통과 및 get_handoff_brief 호출 ===")
# templates/code_review.json 기준:
# expected_artifacts: ['review_report.md', 'diff_patch.diff']
# required_sections: ['보안 취약점 점검', '코드 품질 및 아키텍처', '개선 제안']
valid_summary = "보안 취약점 점검 결과 패치 및 코드 품질/개선 제안 리포트 작성 완료."
valid_body = """## 보안 취약점 점검
인증 토큰 검증 시 알고리즘 강제 지정이 누락된 취약점을 확인했습니다.

## 코드 품질 및 아키텍처
단일 책임 원칙에 따라 핸들러와 검증 로직의 분리가 필요합니다.

## 개선 제안
diff_patch.diff 를 적용하여 HS256 알고리즘을 명시적으로 강제하고 모듈을 리팩토링하세요.
"""
valid_artifacts = ["review_report.md", "diff_patch.diff"]

res_save_ok = send_rpc({
    "jsonrpc": "2.0",
    "id": 6,
    "method": "tools/call",
    "params": {
        "name": "save_result",
        "arguments": {
            "task_id": task_id,
            "summary": valid_summary,
            "body": valid_body,
            "artifacts": valid_artifacts
        }
    }
})
ok_content = res_save_ok.get("result", {}).get("content", [{}])[0].get("text", "")
print(f"save_result 정상 완료 응답:\n{ok_content}")

archive_path = os.path.join(AI_BRIDGE_DIR, "archive", f"{task_id}.json")
outbox_path = os.path.join(AI_BRIDGE_DIR, "outbox", f"{task_id}.md")
print(f"archive 이동 여부: {os.path.exists(archive_path)}")
print(f"outbox 생성 여부: {os.path.exists(outbox_path)}")

print("\n--- get_handoff_brief 도구 호출 ---")
res_brief = send_rpc({
    "jsonrpc": "2.0",
    "id": 7,
    "method": "tools/call",
    "params": {
        "name": "get_handoff_brief",
        "arguments": {
            "task_id": task_id,
            "max_chars": 800
        }
    }
})
brief_raw = res_brief.get("result", {}).get("content", [{}])[0].get("text", "")
brief_data = json.loads(brief_raw)
print("반환된 brief_text:")
print("--------------------------------------------------")
print(brief_data.get("brief_text"))
print("--------------------------------------------------")
print(f"brief_text 길이: {len(brief_data.get('brief_text'))} chars")
print(f"contract_passed: {brief_data.get('contract_passed')}")
print(f"next_ai_prompt: {brief_data.get('next_ai_prompt')}")

proc.stdin.close()
proc.terminate()
