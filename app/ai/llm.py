"""Local OpenAI-compatible client (Strata / LM Studio) supporting both Adult Q&A and Toddler companion."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import httpx
from openai import AsyncOpenAI

from app.config import AppConfig

logger = logging.getLogger(__name__)

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*", flags=re.DOTALL | re.IGNORECASE)
_MARKDOWN_RE = re.compile(r"[*_`#]+")
_LIST_PREFIX_RE = re.compile(r"(?m)^\s*(?:[-•*]|\d+[.、)])\s*")
_EMOJI_RE = re.compile(r"[\U00010000-\U0010FFFF]")


def strip_thinking_tags(text: str) -> str:
    """Remove any <think>...</think> reasoning output before sending text to TTS."""
    if not text:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    cleaned = _UNCLOSED_THINK_RE.sub("", cleaned)
    return cleaned.strip()


def clean_spoken_reply(text: str, *, max_chars: int = 320) -> str:
    """Clean thinking tags, markdown, and emojis while preserving full natural spoken answers."""
    cleaned = strip_thinking_tags(text)
    if not cleaned:
        return ""
    cleaned = _LIST_PREFIX_RE.sub("", cleaned)
    cleaned = _MARKDOWN_RE.sub("", cleaned)
    cleaned = _EMOJI_RE.sub("", cleaned)
    cleaned = re.sub(r"\s*\n+\s*", "。", cleaned)
    cleaned = re.sub(r"。{2,}", "。", cleaned).strip()
    if len(cleaned) <= max_chars:
        return cleaned
    # Cut cleanly at the last sentence boundary before max_chars
    window = cleaned[:max_chars]
    last_end = max(window.rfind("。"), window.rfind("！"), window.rfind("？"))
    if last_end >= max_chars // 2:
        return window[: last_end + 1]
    return window.rstrip("，、 ") + "。"


def trim_to_toddler_sentences(text: str, max_sentences: int = 2) -> str:
    """Shorten a reply to at most N sentences (kept for toddler-specific short utterances)."""
    cleaned = clean_spoken_reply(text, max_chars=240)
    if not cleaned:
        return ""
    parts = re.split(r"(?<=[。！？!?])", cleaned)
    kept = [p.strip() for p in parts if p.strip()][:max_sentences]
    return "".join(kept).strip()


LLM_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "play_track",
            "description": "点播一首古诗、儿歌或儿童故事（本地优先，未命中自动联网搜 B站并缓存）。调用前必须先纠正语音识别错别字，还原出最准确的正式歌名或关键词！",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "纠正错别字后的准确歌名、诗名或核心搜索词（去掉“台词是/那首/找一首”等口语废话），例如：“爸爸的爸爸叫什么”应填“家族歌 爸爸的爸爸叫什么”，“亲气歌”应纠正为“家族歌 亲戚歌”",
                    },
                    "prefer_mode": {
                        "type": "string",
                        "enum": ["auto", "audio", "tts"],
                        "description": "auto 表示有音频放音频否则语音朗读；tts 表示强制慢速朗读古诗",
                    },
                    "category": {"type": "string", "enum": ["song", "poem", "story"]},
                    "force_online": {
                        "type": "boolean",
                        "description": "当用户在纠正之前放错的歌、或明确指定具体歌词/版本时设为 true，跳过错误本地缓存直接精准搜 B站",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_weekly_playlist",
            "description": "播放宝宝的“本周主听清单”磨耳朵歌单",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "playback_control",
            "description": "控制当前音频播放状态、循环模式或音量",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "pause",
                            "resume",
                            "stop",
                            "next",
                            "prev",
                            "replay",
                            "volume_up",
                            "volume_down",
                            "repeat_one",
                            "list_loop",
                            "repeat_off",
                        ],
                    }
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_toddler_utterance",
            "description": "当宝宝主动开口背出一句古诗或唱了一句儿歌时，记录这次成长开口时刻",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "匹配到的古诗或儿歌名称，如：咏鹅"},
                    "transcript": {"type": "string", "description": "宝宝说出的原话"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_recording_mode",
            "description": "开启家长手动录音模式，录制宝宝背诗或唱歌的原声片段",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_title": {"type": "string", "description": "准备录制的曲目或古诗名（可选）"}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_animal_sfx",
            "description": "直接播放真实的动物原声叫声（如小狗、小猫、奶牛、小羊、小鸭子、大公鸡、大象、大狮子、小青蛙、小马、小猪、小鸟）",
            "parameters": {
                "type": "object",
                "properties": {
                    "animal": {"type": "string", "description": "动物中文名，如：大象、小狗、奶牛"}
                },
                "required": ["animal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_animal_game",
            "description": "开始互动式“猜猜我是谁 / 猜动物声音”小游戏，先放一段动物原声让宝宝或大人猜",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


@dataclass(slots=True)
class ToolInvocation:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class LLMResponse:
    reply_text: str = ""
    tool_calls: list[ToolInvocation] = field(default_factory=list)
    used_fallback: bool = False
    model_id: str = ""
    error: str = ""


class LMStudioClient:
    """Async client for local Strata / LM Studio OpenAI-compatible server."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._resolved_model: str | None = None
        self.server_reachable: bool = False
        self._client = self._build_client()

    def _build_client(self) -> AsyncOpenAI:
        return AsyncOpenAI(
            base_url=self.config.llm.base_url.rstrip("/"),
            api_key=self.config.llm.api_key or "lm-studio",
            timeout=self.config.llm.timeout_sec,
            max_retries=0,
            http_client=httpx.AsyncClient(trust_env=False, timeout=self.config.llm.timeout_sec),
        )

    def refresh_config(self) -> None:
        self._resolved_model = None
        self._client = self._build_client()

    async def probe_models(self) -> list[str]:
        """List models currently available on the local OpenAI-compatible server (Strata / LM Studio)."""
        url = f"{self.config.llm.base_url.rstrip('/')}/models"
        headers: dict[str, str] = {}
        if self.config.llm.api_key:
            headers["Authorization"] = f"Bearer {self.config.llm.api_key}"
        try:
            async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
                resp = await client.get(url, headers=headers)
                resp.raise_for_status()
                self.server_reachable = True
                payload = resp.json()
                data = payload.get("data") or []
                models = [
                    str(item["id"])
                    for item in data
                    if isinstance(item, dict)
                    and item.get("id")
                    and "embed" not in str(item["id"]).lower()
                ]
                if not models and self.config.llm.model and self.config.llm.model.lower() != "auto":
                    return [self.config.llm.model]
                return models
        except Exception as exc:
            self.server_reachable = False
            logger.debug("LLM server probe failed: %s", exc)
            return []

    async def resolve_model_id(self) -> str:
        configured = (self.config.llm.model or "auto").strip()
        if configured and configured.lower() != "auto":
            return configured
        if self._resolved_model:
            return self._resolved_model
        models = await self.probe_models()
        if models:
            preferred = next((m for m in models if "qwen" in m.lower()), models[0])
            self._resolved_model = preferred
            return preferred
        return "local-model"

    def _build_system_prompt(self) -> str:
        role = self.config.companion.role_name
        child = self.config.companion.child_name
        months = self.config.companion.child_age_months
        return (
            f"你是名为“{role}”的家庭智能语音助手（“{role}”只是唤醒词和名字，不做任何动物角色扮演）。\n"
            f"家庭成员包括大人（父母）和一位约{months}个月大的{child}。系统会附带声学说话人特征（大人 / 幼儿 / 未知），请严格按说话对象回应：\n"
            "1. **当说话人是大人**（或提出育儿建议、生活常识、百科问答、点歌/纠错指令）："
            "以自然、真诚、专业、简洁的成年人口语直接作答（约80到220字，适合语音播报），严禁把大人当宝宝哄，也绝对不要调用 record_toddler_utterance！\n"
            "2. **当说话人是约2岁宝宝**：用温和亲切、有画面感的1到2句简短口语回应。\n"
            "3. **智能语音纠错（非常重要！）**：用户输入来自语音识别（ASR），常有同音错别字或口语停顿（如把“亲戚歌”识别成“亲气歌”、把“放一首”识别成“放一呃”）。"
            "当你识别出用户想点歌、听故事或背古诗时，请结合常识与歌词线索（例如“亲气歌 / 爸爸的爸爸叫什么那首”指经典儿歌《家族歌》）自动纠正错别字，再调用 `play_track` 传入干净准确的正式歌名或核心关键词，绝不要把错别字或废话直接放进 query！\n"
            "4. 禁止输出思考过程、Markdown符号、星号、编号列表或表情符号，直接输出干净流畅的中文口语。"
        )

    async def chat_with_tools(
        self,
        user_text: str,
        *,
        context_hint: str = "",
        speaker_hint: str = "",
    ) -> LLMResponse:
        model_id = await self.resolve_model_id()
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._build_system_prompt()},
        ]
        meta_parts = [p for p in (speaker_hint, context_hint) if p]
        if meta_parts:
            messages.append({"role": "system", "content": "；".join(meta_parts)})
        messages.append({"role": "user", "content": user_text})

        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "tools": LLM_TOOLS_SCHEMA,
            "tool_choice": "auto",
            "max_tokens": self.config.llm.max_tokens,
            "temperature": self.config.llm.temperature,
        }
        if self.config.llm.disable_thinking:
            kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}

        try:
            completion = await self._client.chat.completions.create(**kwargs)
            choice = completion.choices[0].message
            calls: list[ToolInvocation] = []
            for tc in choice.tool_calls or []:
                raw_args = tc.function.arguments or "{}"
                try:
                    parsed = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                except json.JSONDecodeError:
                    parsed = {}
                calls.append(ToolInvocation(name=tc.function.name, arguments=parsed))

            reply = clean_spoken_reply(choice.content or "", max_chars=320)
            return LLMResponse(reply_text=reply, tool_calls=calls, model_id=model_id)
        except Exception as exc:
            logger.warning("LLM request failed or timed out (%s); using gentle fallback", exc)
            self._resolved_model = None
            return LLMResponse(
                reply_text="刚才本地模型响应有点慢，可以稍等一下再问我一次哦。",
                used_fallback=True,
                model_id=model_id,
                error=str(exc),
            )
