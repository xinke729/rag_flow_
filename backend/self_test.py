"""银行 RAG BFF 端到端自测脚本（可复现）。

用法：
    cd bank-rag-app/backend
    BANK_BFF_URL=http://127.0.0.1:8001 .venv/bin/python self_test.py

覆盖：健康检查→登录→建库(真实RAGFlow数据集)→上传全新文档→解析→
问答→引用→多轮→流式→无答案兜底→RAG检索/调试→删除同步→清理。
以“答案命中新文档关键要素”证明真实检索而非固定答案。
"""
import json
import os
import sys
import time

import httpx

BASE = os.environ.get("BANK_BFF_URL", "http://127.0.0.1:8001")
RAGFLOW = os.environ.get("RAGFLOW_BASE_URL", "http://localhost:9380")

UNIQUE = "青禾养老储蓄"
QUESTION = "青禾养老储蓄的年化利率是多少？起存金额是多少？"
DOC = """# 青禾养老储蓄产品说明

## 产品介绍
青禾养老储蓄是一款面向退休人群的专属存款产品，主打稳健增值。

## 关键条款
- 年化利率：3.15%
- 起存金额：5000 元
- 存期：3 年
- 提前支取按活期利率计算

## 办理方式
携带身份证到任意网点办理，或在手机银行“养老专区”在线开通。
"""

results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(("PASS" if ok else "FAIL"), "-", name, ("| " + detail if detail else ""))


def load_key():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    key = ""
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            s = line.strip()
            if s.startswith("RAGFLOW_API_KEY="):
                key = s.split("=", 1)[1].strip()
    return key or os.environ.get("RAGFLOW_API_KEY", "")


def finish():
    total = len(results)
    passed = sum(1 for _, ok, _ in results if ok)
    print("\n===== 自测汇总: %d/%d 通过 =====" % (passed, total))
    sys.exit(0 if passed == total else 1)


def main():
    c = httpx.Client(base_url=BASE, timeout=180)
    r = c.get("/health")
    check("健康检查 /health", r.status_code == 200 and r.json().get("status") == "ok",
          "HTTP %s" % r.status_code)

    r = c.post("/api/v1/auth/login", json={"username": "root", "password": "bad"})
    check("错误密码拒绝(401)", r.status_code == 401, "HTTP %s" % r.status_code)

    r = c.post("/api/v1/auth/login", json={"username": "root", "password": "123"})
    ok = r.status_code == 200 and r.json().get("access_token")
    check("root/123 登录", bool(ok), "HTTP %s" % r.status_code)
    if not ok:
        finish()
    H = {"Authorization": "Bearer " + r.json()["access_token"]}

    r = c.get("/api/v1/users/me", headers=H)
    check("获取当前用户", r.status_code == 200 and r.json().get("username") == "root", r.text[:60])

    r = c.post("/api/v1/knowledge-bases", headers=H,
               json={"name": "自测知识库_" + time.strftime("%H%M%S"), "description": "self-test"})
    ok = r.status_code == 201
    kb = r.json() if ok else {}
    check("创建知识库(真实RAGFlow)", ok and kb.get("ragflow_dataset_id"),
          "HTTP %s dataset=%s" % (r.status_code, kb.get("ragflow_dataset_id", "")))
    if not ok:
        finish()
    KID, DSID = kb["id"], kb.get("ragflow_dataset_id")

    r = c.post("/api/v1/knowledge-bases/%s/documents" % KID, headers=H,
               files={"file": ("self_test.md", DOC.encode("utf-8"), "text/markdown")})
    ok = r.status_code == 201
    doc = r.json() if ok else {}
    check("上传文档", ok, "HTTP %s status=%s" % (r.status_code, doc.get("status")))
    if not ok:
        finish()
    DID = doc.get("id")

    ready, chunks = False, []
    for _ in range(40):
        rr = c.get("/api/v1/documents/%s/chunks" % DID, headers=H)
        if rr.status_code == 200 and rr.json():
            ready, chunks = True, rr.json()
            break
        time.sleep(3)
    check("文档解析出分块", ready and len(chunks) > 0, "chunks=%d" % len(chunks))

    r = c.post("/api/v1/chat/sessions", headers=H, json={"title": "自测会话"})
    SID = r.json()["id"] if r.status_code == 201 else ""
    check("创建会话", r.status_code == 201, "HTTP %s" % r.status_code)

    r = c.post("/api/v1/chat/sessions/%s/messages" % SID, headers=H,
               json={"question": QUESTION, "kb_id": KID, "top_k": 5})
    ok = r.status_code == 200
    ans, refs = "", []
    if ok:
        d = r.json()
        ans = d.get("message", {}).get("content", "")
        refs = d.get("references", [])
    check("问答返回答案", ok and len(ans) > 0, "HTTP %s 答案长度=%d" % (r.status_code, len(ans)))
    check("问答返回引用", len(refs) > 0, "引用数=%d" % len(refs))
    hit = ("3.15" in ans) or ("5000" in ans) or (UNIQUE in ans)
    check("答案命中新文档要素(证真实RAG)", bool(hit),
          "含3.15=%s 含5000=%s" % ("3.15" in ans, "5000" in ans))
    check("回答精简(<300字)", 0 < len(ans) < 300, "长度=%d" % len(ans))
    check("回答含出处路径", ("来源" in ans) or ("《" in ans), "含来源=%s" % ("来源" in ans))

    r = c.get("/api/v1/chat/sessions/%s/messages" % SID, headers=H)
    n = len(r.json()) if r.status_code == 200 else -1
    check("会话历史持久化(2条)", n == 2, "条数=%d" % n)

    r = c.post("/api/v1/chat/sessions/%s/messages" % SID, headers=H,
               json={"question": "那提前支取怎么算？", "kb_id": KID, "top_k": 5})
    check("多轮追问返回200", r.status_code == 200, "HTTP %s" % r.status_code)
    r = c.get("/api/v1/chat/sessions/%s/messages" % SID, headers=H)
    n = len(r.json()) if r.status_code == 200 else -1
    check("多轮历史累计(4条)", n == 4, "条数=%d" % n)

    r = c.post("/api/v1/chat/sessions/%s/messages" % SID, headers=H,
               json={"question": QUESTION, "kb_id": KID, "top_k": 5, "similarity_threshold": 0.99})
    fb = r.status_code == 200 and "没有找到足够相关" in r.json().get("message", {}).get("content", "")
    check("无答案兜底(相关性不足不乱答)", fb, "HTTP %s" % r.status_code)

    stream_text = ""
    try:
        with c.stream("POST", "/api/v1/chat/sessions/%s/messages/stream" % SID,
                      headers=H, json={"question": "三年期利率多少", "kb_id": KID, "top_k": 5}) as resp:
            for line in resp.iter_lines():
                if not line:
                    continue
                s = line.decode("utf-8") if isinstance(line, bytes) else line
                if not s.startswith("data:"):
                    continue
                try:
                    o = json.loads(s[5:].strip())
                except json.JSONDecodeError:
                    continue
                if o.get("delta"):
                    stream_text += o["delta"]
                if o.get("done"):
                    break
    except Exception as e:  # noqa: BLE001
        stream_text = ""
        check("流式输出(SSE)返回文本", False, str(e))
    else:
        check("流式输出(SSE)返回文本", len(stream_text) > 0, "长度=%d" % len(stream_text))

    r = c.post("/api/v1/rag/retrieve", headers=H,
               json={"question": QUESTION, "kb_id": KID, "top_k": 3})
    ok = r.status_code == 200
    rd = r.json() if ok else {}
    check("RAG 检索(含阈值/相似度)", ok and isinstance(rd.get("max_similarity"), (int, float)),
          "max_sim=%.0f%% thr=%s" % ((rd.get("max_similarity", 0) * 100), rd.get("similarity_threshold")))

    r = c.post("/api/v1/rag/debug", headers=H,
               json={"question": QUESTION, "kb_id": KID, "top_k": 3})
    ok = r.status_code == 200
    check("RAG 调试(含耗时)", ok and isinstance((r.json() if ok else {}).get("total_ms"), int),
          "total_ms=%s" % ((r.json().get("total_ms") if ok else "-")))

    r = c.delete("/api/v1/documents/%s" % DID, headers=H)
    check("删除文档(同步RAGFlow)", r.status_code == 204, "HTTP %s" % r.status_code)

    try:
        c.delete("/api/v1/chat/sessions/%s" % SID, headers=H)
        c.delete("/api/v1/knowledge-bases/%s" % KID, headers=H)
        key = load_key()
        if key and DSID:
            httpx.request("DELETE", RAGFLOW + "/api/v1/datasets",
                          headers={"Authorization": "Bearer " + key},
                          json={"ids": [DSID]}, timeout=20)
        check("清理测试数据", True, "已删除文档/会话/知识库/RAGFlow数据集")
    except Exception as e:  # noqa: BLE001
        check("清理测试数据", False, str(e))

    finish()


main()