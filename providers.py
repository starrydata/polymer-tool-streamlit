from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

TimerCallback = Callable[[float], None] | None

CLAUDE_CLI_MODELS = {
    "Opus 4.7 (推奨、output 制限なし)": "claude-opus-4-7",
    "Sonnet 4.6 (output 32k 上限、途中切れリスク)": "claude-sonnet-4-6",
    "Haiku 4.5 (output 32k 上限、途中切れリスク)": "claude-haiku-4-5",
}

ANTHROPIC_API_MODELS = {
    "Claude Opus 4.7 (推奨)": "claude-opus-4-7",
    "Claude Sonnet 4.6": "claude-sonnet-4-6",
    "Claude Haiku 4.5": "claude-haiku-4-5",
}

OPENAI_MODELS = {
    "GPT-5 (推奨)": "gpt-5",
    "GPT-5 mini": "gpt-5-mini",
    "o1": "o1",
    "GPT-4o": "gpt-4o",
}

GEMINI_MODELS = {
    "Gemini 3.8 Flash (推奨)": "gemini-3.8-flash",
    "Gemini 2.5 Flash": "gemini-2.5-flash",
    "Gemini 2.5 Flash-Lite": "gemini-2.5-flash-lite",
}

OLLAMA_MODELS = {
    "qwen3.5:35b-a3b (starryai 推奨)": "qwen3.5:35b-a3b",
    "qwen2.5:72b": "qwen2.5:72b",
    "qwen2.5:32b": "qwen2.5:32b",
    "qwen2.5:14b": "qwen2.5:14b",
    "llama3.3:70b": "llama3.3:70b",
}

DEFAULT_TIMEOUT = 900
_THINKING_BUDGET = {"low": 0, "medium": 8000, "high": 24000}


def extract_json_block(text: str) -> dict[str, Any]:
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    candidate = fenced.group(1) if fenced else None
    if candidate is None:
        brace = re.search(r"(\{.*\})", text, re.DOTALL)
        if brace:
            candidate = brace.group(1)
    if candidate is None:
        raise ValueError("JSON ブロックが見つかりません")
    return json.loads(candidate)


def _user_prompt(pdf_name: str) -> str:
    return (
        "Instructions に厳密に従って、次の PDF を抽出してください。\n"
        f"PDF: {pdf_name}\n\n"
        "本文: ```json ... ``` ブロックで Artifact の JSON だけを返し、"
        "続けて「## MolScribe 確認推奨リスト」を書いてください。"
    )


def claude_cli_available() -> bool:
    return shutil.which("claude") is not None


def run_claude_cli(
    pdf_path: Path,
    instructions: str,
    model: str,
    effort: str,
    api_key: str | None = None,
    timer: TimerCallback = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[dict[str, Any], str, float]:
    if not claude_cli_available():
        raise RuntimeError(
            "`claude` コマンドが見つかりません。Claude Code をインストールして "
            "`claude /login` してください。"
        )

    prompt = (
        "Instructions に厳密に従って、次の PDF を抽出してください。\n"
        f"PDF パス: {pdf_path}\n\n"
        "本文: ```json ... ``` ブロックで Artifact の JSON だけを返し、"
        "続けて「## MolScribe 確認推奨リスト」を書いてください。"
    )
    cmd = [
        "claude", "-p", prompt,
        "--system-prompt", instructions,
        "--output-format", "json",
        "--model", model,
        "--effort", effort,
        "--tools", "Read",
        "--permission-mode", "bypassPermissions",
        "--add-dir", str(pdf_path.parent),
        "--exclude-dynamic-system-prompt-sections",
        "--disable-slash-commands",
        "--setting-sources", "user",
        "--no-session-persistence",
    ]

    start = time.monotonic()
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        while proc.poll() is None:
            if timer:
                timer(time.monotonic() - start)
            if time.monotonic() - start > timeout:
                proc.kill()
                raise RuntimeError(f"claude 実行がタイムアウト ({timeout}s)")
            time.sleep(0.5)
        stdout, stderr = proc.communicate()
    finally:
        if proc.poll() is None:
            proc.kill()

    elapsed = time.monotonic() - start
    if proc.returncode != 0:
        raise RuntimeError(
            f"claude 実行失敗 (exit={proc.returncode}, {elapsed:.1f}s):\n"
            f"{(stderr or '')[-2000:]}"
        )

    payload = json.loads(stdout)
    result_text = payload.get("result") or payload.get("response") or ""
    if not result_text:
        raise RuntimeError("Claude からの応答が空でした")

    extracted = extract_json_block(result_text)
    return extracted, result_text, elapsed


def run_anthropic_api(
    pdf_path: Path,
    instructions: str,
    model: str,
    effort: str,
    api_key: str | None = None,
    timer: TimerCallback = None,
) -> tuple[dict[str, Any], str, float]:
    if not api_key:
        raise RuntimeError("Anthropic API キーが必要です (サイドバーで入力してください)")

    from anthropic import Anthropic

    client = Anthropic(api_key=api_key)
    b64 = base64.standard_b64encode(pdf_path.read_bytes()).decode()
    max_tokens = 64000 if "opus" in model.lower() else 32000

    kwargs: dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "system": instructions,
        "thinking": {"type": "adaptive"},
        "output_config": {"effort": effort},
        "messages": [{
            "role": "user",
            "content": [
                {
                    "type": "document",
                    "source": {
                        "type": "base64",
                        "media_type": "application/pdf",
                        "data": b64,
                    },
                },
                {"type": "text", "text": _user_prompt(pdf_path.name)},
            ],
        }],
    }

    start = time.monotonic()
    with client.messages.stream(**kwargs) as stream:
        for _ in stream:
            if timer:
                timer(time.monotonic() - start)
        final = stream.get_final_message()
    elapsed = time.monotonic() - start

    text = "".join(
        block.text for block in final.content if getattr(block, "type", "") == "text"
    )
    if not text:
        raise RuntimeError("Anthropic API の応答が空です")
    extracted = extract_json_block(text)
    return extracted, text, elapsed


def run_openai_api(
    pdf_path: Path,
    instructions: str,
    model: str,
    effort: str,
    api_key: str | None = None,
    timer: TimerCallback = None,
) -> tuple[dict[str, Any], str, float]:
    if not api_key:
        raise RuntimeError("OpenAI API キーが必要です (サイドバーで入力してください)")

    from openai import OpenAI

    client = OpenAI(api_key=api_key)
    b64 = base64.standard_b64encode(pdf_path.read_bytes()).decode()
    data_url = f"data:application/pdf;base64,{b64}"

    messages = [
        {"role": "system", "content": instructions},
        {
            "role": "user",
            "content": [
                {
                    "type": "file",
                    "file": {"filename": pdf_path.name, "file_data": data_url},
                },
                {"type": "text", "text": _user_prompt(pdf_path.name)},
            ],
        },
    ]

    kwargs: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
    if any(k in model.lower() for k in ("o1", "o3", "gpt-5")):
        kwargs["reasoning_effort"] = effort

    start = time.monotonic()
    chunks: list[str] = []
    for chunk in client.chat.completions.create(**kwargs):
        if chunk.choices and chunk.choices[0].delta.content:
            chunks.append(chunk.choices[0].delta.content)
        if timer:
            timer(time.monotonic() - start)
    elapsed = time.monotonic() - start

    text = "".join(chunks)
    if not text:
        raise RuntimeError("OpenAI API の応答が空です")
    extracted = extract_json_block(text)
    return extracted, text, elapsed


def run_gemini_api(
    pdf_path: Path,
    instructions: str,
    model: str,
    effort: str,
    api_key: str | None = None,
    timer: TimerCallback = None,
) -> tuple[dict[str, Any], str, float]:
    if not api_key:
        raise RuntimeError("Gemini API キーが必要です (サイドバーで入力してください)")

    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    budget = _THINKING_BUDGET[effort]

    config_kwargs: dict[str, Any] = {"system_instruction": instructions}
    if "2.5" in model or model.startswith("gemini-3"):
        config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=budget)
    config = types.GenerateContentConfig(**config_kwargs)

    contents = [
        types.Part.from_bytes(
            data=pdf_path.read_bytes(), mime_type="application/pdf"
        ),
        _user_prompt(pdf_path.name),
    ]

    start = time.monotonic()
    chunks: list[str] = []
    for chunk in client.models.generate_content_stream(
        model=model, contents=contents, config=config
    ):
        if chunk.text:
            chunks.append(chunk.text)
        if timer:
            timer(time.monotonic() - start)
    elapsed = time.monotonic() - start

    text = "".join(chunks)
    if not text:
        raise RuntimeError("Gemini API の応答が空です")
    extracted = extract_json_block(text)
    return extracted, text, elapsed


def _ollama_host() -> str:
    return os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")


def run_ollama(
    pdf_path: Path,
    instructions: str,
    model: str,
    effort: str,
    api_key: str | None = None,
    timer: TimerCallback = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[dict[str, Any], str, float]:
    import fitz  # PyMuPDF

    from openai import OpenAI

    host = _ollama_host()

    try:
        doc = fitz.open(str(pdf_path))
        pages = [doc[i].get_text() for i in range(len(doc))]
        doc.close()
        pdf_text = "\n\n".join(pages)
    except Exception as e:
        raise RuntimeError(f"PDF テキスト抽出失敗: {e}")

    MAX_CHARS = 60000
    if len(pdf_text) > MAX_CHARS:
        pdf_text = pdf_text[:MAX_CHARS] + "\n...(文字数上限により以下省略)"

    client = OpenAI(base_url=f"{host}/v1", api_key="ollama")
    messages = [
        {"role": "system", "content": instructions},
        {
            "role": "user",
            "content": (
                f"以下は論文 PDF のテキストです。\n\n{pdf_text}\n\n---\n\n"
                + _user_prompt(pdf_path.name)
            ),
        },
    ]

    start = time.monotonic()
    chunks: list[str] = []
    try:
        for chunk in client.chat.completions.create(
            model=model, messages=messages, stream=True, timeout=timeout
        ):
            if chunk.choices and chunk.choices[0].delta.content:
                chunks.append(chunk.choices[0].delta.content)
            if timer:
                timer(time.monotonic() - start)
            if time.monotonic() - start > timeout:
                raise RuntimeError(f"Ollama 実行がタイムアウト ({timeout}s)")
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(
            f"Ollama ({host}) への接続に失敗しました。Ollama が起動しているか確認してください。\n{e}"
        )
    elapsed = time.monotonic() - start

    text = "".join(chunks)
    if not text:
        raise RuntimeError("Ollama の応答が空です")
    extracted = extract_json_block(text)
    return extracted, text, elapsed


PROVIDERS: dict[str, dict[str, Any]] = {
    "Claude Code CLI (要ローカルログイン)": {
        "runner": run_claude_cli,
        "models": CLAUDE_CLI_MODELS,
        "needs_api_key": False,
        "key_label": None,
        "key_link": None,
    },
    "Anthropic API (Claude)": {
        "runner": run_anthropic_api,
        "models": ANTHROPIC_API_MODELS,
        "needs_api_key": True,
        "key_label": "ANTHROPIC_API_KEY",
        "key_link": "https://console.anthropic.com/settings/keys",
    },
    "OpenAI API (GPT)": {
        "runner": run_openai_api,
        "models": OPENAI_MODELS,
        "needs_api_key": True,
        "key_label": "OPENAI_API_KEY",
        "key_link": "https://platform.openai.com/api-keys",
    },
    "Google Gemini API": {
        "runner": run_gemini_api,
        "models": GEMINI_MODELS,
        "needs_api_key": True,
        "key_label": "GEMINI_API_KEY",
        "key_link": "https://aistudio.google.com/apikey",
    },
    "Ollama (ローカル LLM)": {
        "runner": run_ollama,
        "models": OLLAMA_MODELS,
        "needs_api_key": False,
        "key_label": None,
        "key_link": None,
    },
}
