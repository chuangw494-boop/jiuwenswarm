# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Select bounded native routes for a finalized utterance, without issuing OS input."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

if __package__:
    from . import jiuwendive_apps as apps
    from . import jiuwendive_browser as browser
    from . import jiuwendive_environment as environment
    from .jiuwendive_actions import Action, clean, plan_speech
    from .jiuwendive_file_voice import studio_addressed, studio_query, studio_wish
else:
    import jiuwendive_apps as apps
    import jiuwendive_browser as browser
    import jiuwendive_environment as environment
    from jiuwendive_actions import Action, clean, plan_speech
    from jiuwendive_file_voice import studio_addressed, studio_query, studio_wish


async def desktop_handoff(text: str) -> str | None:
    """Only the application main process can open a native tool or approve a concrete proposal."""
    wish = studio_wish(text)
    if wish is not None:
        return json.dumps({"studio": wish}, ensure_ascii=True)
    if studio_query(text):
        return json.dumps({"study": text.strip()}, ensure_ascii=True)
    if studio_addressed(text):
        return "blocked"
    request = environment.environment_request(text)
    if not request:
        return None
    zh = bool(re.search(r"[\u3400-\u9fff]", text))
    plan = await asyncio.to_thread(environment.plan_environment, request.tool, zh=zh)
    if request.inspect_only:
        label = plan.summary
        if plan.action in {"install", "path"}:
            label = request.guidance(plan.updates if plan.action == "path" else (), zh)
        return json.dumps({"notice": label[:480]}, ensure_ascii=True)
    if plan.action not in {"install", "path"}:
        return json.dumps({"notice": plan.summary[:480]}, ensure_ascii=True)
    return json.dumps({"setup": request.tool})


_PROJECT_PREFIX = re.compile(r"^(?:再 *)?在(?:当前的?|这个|本)(?:项目|工程|工作区)(?:里(?:面)?|中|内)[, ]*")
_TEXT_PREFIX = re.compile(
    r"^(?:再 *)?在(?:里面|里边|这里|这儿|(?:当前的?|这个|本)(?:文档|文件|文稿)(?:里(?:面)?|中|内))[, ]*"
)


def _project_followup(text: str) -> list[Action] | None:
    """Limit a relative project request to the existing editor's guarded file and command routes."""
    speech = browser.continuation(clean(text))
    prefix = _PROJECT_PREFIX.match(speech)
    if not prefix:
        return None
    plan = plan_speech(speech[prefix.end():], in_editor=True)
    if len(plan) == 1 and plan[0].kind == "ask" and plan[0].target == "path":
        return plan
    if all(item.kind == "editor" and item.target in {"create_file", "open_file", "command"} for item in plan):
        return plan
    return []


def _text_followup(text: str) -> list[Action]:
    """Keep a quoted dictation in the active text editor. Never add a submit or switch step."""
    speech = browser.continuation(clean(text))
    prefix = _TEXT_PREFIX.match(speech)
    if not prefix:
        return []
    body = clean(speech[prefix.end():])
    if not re.match(r'^(?:输入|键入|打字)[ :]*["“「‘]', body):
        return []
    plan = plan_speech(body)
    if len(plan) == 1 and plan[0].kind == "instant" and plan[0].params["intent"].kind == "type":
        return plan
    return []


def page_operation(text: str, focus: Any, plan: list[Action]) -> Action | None:
    """Resolve only a complete, standalone browser selection or movement."""
    if (len(plan) > 1 or len(text) > 600 or not text.isprintable()
            or (plan and plan[0].kind not in {"instant", "open", "control"})):
        return None
    single = plan[0] if plan else None
    if single and single.kind == "instant" and single.params["intent"].kind != "scroll":
        return None
    if single and single.kind == "control" and single.target != "click":
        return None
    name = browser.foreground_browser(focus)
    if not name:
        return None
    if number := browser.page_request(text):
        return Action("page", number, {"browser": name})
    if motion := browser.scroll_request(text):
        return Action("scroll_page", motion, {"browser": name})
    request = browser.result_request(text)
    if not request or browser.plan_browser(text, in_browser=True):
        return None
    control = single if single and single.kind == "control" else None
    return Action("result", "open", {"request": request, "browser": name, "control": control})


class DesktopRoutes:
    """Cache names, never foreground handles. Re-check process identity with each input."""

    def __init__(self) -> None:
        self.installed: tuple[apps.InstalledApp, ...] = ()
        self.next_scan = 0.0

    async def resolve(
        self, text: str, focus: Any, plan: list[Action], *, editor_project: bool = False,
    ) -> list[Action]:
        if len(text) > 600 or not text.isprintable():
            return plan
        if not plan and (search := browser.search_selection(text, in_browser=bool(browser.foreground_browser(focus)))):
            operation, request = search
            return [Action("search_result", "open", {"operation": operation, "request": request})]
        operation = page_operation(text, focus, plan)
        if operation and (operation.kind != "result" or operation.params["request"].explicit
                          or operation.params["control"]):
            return [operation]
        if plan and any(item.kind in {"editor", "ask", "control", "pointer"} for item in plan):
            return plan
        if plan and plan[0].kind == "instant" and plan[0].params["intent"].kind == "type":
            return plan
        name = browser.foreground_browser(focus)
        speech = text.strip()
        if editor_project and not name and not plan and focus.window and not focus.secure:
            # The caller verifies the editor PID and project. Native input rechecks the live window and title.
            project = _project_followup(speech)
            if project is not None:
                return project
        action = browser.plan_browser(speech, in_browser=bool(name))
        cross_app = False
        if action and action.op == "blocked":
            # A browser in front does not own an explicit, independent app
            # sequence. Rejected URLs and browser-scoped requests stay blocked.
            if not (len(plan) > 1 and all(item.kind == "instant" for item in plan)):
                cross_app = bool(name) and browser.plan_browser(speech) is None
                if not cross_app:
                    return [Action("blocked")]
        elif action:
            return [Action("web", action.op, {"operation": action})]
        if not cross_app and plan and not any(item.kind in {"open", "active_browser"} for item in plan):
            return plan
        if time.monotonic() >= self.next_scan:
            self.installed = await asyncio.to_thread(apps.discover_apps)
            self.next_scan = time.monotonic() + 90
        foreground = apps.app_for_pid(focus.pid, self.installed)
        if (not plan and not cross_app and foreground and foreground.family == "text"
                and getattr(focus, "editable", False) and apps.app_focused(focus, foreground)):
            dictation = _text_followup(speech)
            if dictation:
                return dictation
        # Pin the launch to a verified editor before passing the existing
        # dictation intent through normal field, consent and takeover checks.
        if (cross_app and len(plan) == 2 and plan[0].kind == "open" and plan[1].kind == "instant"
                and plan[1].params["intent"].kind == "type"):
            target = apps.resolve_app(plan[0].target, self.installed)
            if target and target.family == "text":
                return [Action("app", "open", {"operation": apps.AppAction(target, "open")}), plan[1]]
        actions = apps.plan_app(speech, self.installed, foreground=foreground)
        if cross_app and not (len(actions) > 1 and actions[0].command == "open"):
            return [Action("blocked")]
        if actions:
            return [Action("app", step.command, {"operation": step}) for step in actions]
        if operation and not (plan and apps.uses_system_launcher(plan[0].target, self.installed)):
            return [operation]
        # Do not retry an ambiguous spoken label under a translated name.
        if len(plan) == 1 and plan[0].kind == "open" and not apps.uses_system_launcher(plan[0].target, self.installed):
            return []
        return plan
