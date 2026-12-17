"""统一 Agent 运行时：驱动一次完整的 agent 执行（规划 → 工具 → 观察 → 再规划）。

在原有执行循环基础上新增两项工业能力：
- **可阻断策略（Hook→Policy）**：`before_llm` / `before_tool` 的钩子可返回
  `{"action":"deny|require_approval|rewrite","reason":...}` 参与拦截/改写；默认 `allow`。
- **持久化检查点**：每个关键节点把 `state` 落盘（`checkpoint_store`），支持进程重启续跑/回放。

事件协议与旧 `think_loop` 一致（`hook` / `approval` / `tool`），上层 SSE 无需改动；
审批暂停后再次 `run(state)` 即从断点续跑。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any


class AgentRuntime:
    """可复用的 agent 执行运行时。"""

    def run(self, state: dict[str, Any]) -> AsyncIterator[tuple[str, Any]]:
        return self._run(state)

    def resume(self, state: dict[str, Any]) -> AsyncIterator[tuple[str, Any]]:
        return self._run(state)

    @staticmethod
    def _ckpt_save(state: dict[str, Any]) -> None:
        try:
            from backend.services import checkpoint_store

            checkpoint_store.save(state)
        except Exception:  # noqa: BLE001 - 检查点失败不影响执行
            pass

    async def _run(self, state: dict[str, Any]) -> AsyncIterator[tuple[str, Any]]:
        from backend.services import think_agent as ta

        while state["step"] < state["max_steps"]:
            pre = ta.run_policy("before_llm", {"step": state["step"], "session_id": state["session_id"]})
            for log in pre["logs"]:
                yield ("hook", log)
            if pre["decision"]["action"] == "deny":
                state["final"] = "请求被策略拦截：" + str(pre["decision"].get("reason", ""))
                self._ckpt_save(state)
                return

            send_messages = ta._context_fit(state["messages"])
            try:
                resp = await asyncio.to_thread(
                    ta.llm.chat,
                    send_messages,
                    temperature=0.5,
                    tools=ta._tools().openai_tools(),
                    tool_choice="auto",
                )
            except Exception as exc:  # noqa: BLE001 - 统一转成友好提示
                state["final"] = ta.friendly_llm_error(exc)
                for log in ta.run_hooks("on_error", {"error": str(exc), "friendly": state["final"]}):
                    yield ("hook", log)
                self._ckpt_save(state)
                return

            msg = resp.choices[0].message
            calls = list(msg.tool_calls or [])
            entry: dict[str, Any] = {"role": "assistant", "content": msg.content or ""}
            if calls:
                entry["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"},
                    }
                    for tc in calls
                ]
            state["messages"].append(entry)
            for log in ta.run_hooks("after_llm", {"tool_calls": len(calls), "preview": (msg.content or "")[:120]}):
                yield ("hook", log)

            if not calls:
                state["final"] = await asyncio.to_thread(
                    ta._structured_final, state, (msg.content or "").strip()
                )
                self._ckpt_save(state)
                return

            paused = False
            for index, tc in enumerate(calls):
                name = tc.function.name
                args = ta._parse_args(tc.function.arguments or "{}")
                policy = ta.run_policy(
                    "before_tool", {"name": name, "arguments": args, "sensitive": ta.is_sensitive(name)}
                )
                for log in policy["logs"]:
                    yield ("hook", log)
                decision = policy["decision"]

                if decision["action"] == "deny":
                    deny_note = {"status": "denied", "reason": decision.get("reason", "")}
                    yield (
                        "tool",
                        {
                            "tool_call_id": tc.id,
                            "name": name,
                            "title": ta.title(name),
                            "arguments": args,
                            "ok": False,
                            "summary": f"{ta.title(name)}被策略拦截：{decision.get('reason', '')}",
                            "data": deny_note,
                        },
                    )
                    state["messages"].append(
                        {"role": "tool", "tool_call_id": tc.id, "content": json.dumps(deny_note, ensure_ascii=False)}
                    )
                    continue

                if decision["action"] == "rewrite" and isinstance(decision.get("arguments"), dict):
                    args = decision["arguments"]

                need_approval = decision["action"] == "require_approval" or ta.is_sensitive(name)
                if need_approval and not state["approved_calls"].get(tc.id):
                    state["pending"] = {
                        "tool_call_id": tc.id,
                        "name": name,
                        "arguments": args,
                        "title": ta.title(name),
                    }
                    for rest in calls[index + 1:]:
                        state["messages"].append(
                            {
                                "role": "tool",
                                "tool_call_id": rest.id,
                                "content": json.dumps(
                                    {"status": "not_executed", "note": "本次未执行，待重新规划"},
                                    ensure_ascii=False,
                                ),
                            }
                        )
                    self._ckpt_save(state)
                    yield (
                        "approval",
                        {
                            "session_id": state["session_id"],
                            "tool_call_id": tc.id,
                            "name": name,
                            "title": ta.title(name),
                            "arguments": args,
                        },
                    )
                    paused = True
                    break

                result = await asyncio.to_thread(ta.run_tool, name, args)
                for log in ta.run_hooks(
                    "after_tool", {"name": name, "ok": result["ok"], "summary": result["summary"]}
                ):
                    yield ("hook", log)
                yield (
                    "tool",
                    {
                        "tool_call_id": tc.id,
                        "name": name,
                        "title": ta.title(name),
                        "arguments": args,
                        "ok": result["ok"],
                        "summary": result["summary"],
                        "data": result.get("data", {}),
                    },
                )
                tool_content = json.dumps(result, ensure_ascii=False)[: ta.config.TOKEN_TOOL_RESULT_CHARS]
                state["messages"].append({"role": "tool", "tool_call_id": tc.id, "content": tool_content})
            if paused:
                return
            state["step"] += 1
            self._ckpt_save(state)

        if not state.get("final"):
            try:
                resp = await asyncio.to_thread(ta.llm.chat, ta._context_fit(state["messages"]), temperature=0.4)
                fallback = (resp.choices[0].message.content or "").strip()
            except Exception as exc:  # noqa: BLE001 - 兜底
                fallback = ta.friendly_llm_error(exc)
            state["final"] = await asyncio.to_thread(ta._structured_final, state, fallback)
            self._ckpt_save(state)


_RUNTIME = AgentRuntime()


def get_runtime() -> AgentRuntime:
    return _RUNTIME