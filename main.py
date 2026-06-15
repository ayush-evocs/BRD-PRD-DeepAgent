from __future__ import annotations

import argparse
import base64
import html
import json
import os
import queue
import re
import shutil
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
# from brd_format_v2 import BRD_FORMAT

import requests
from deepagents import (
    GeneralPurposeSubagentProfile,
    HarnessProfile,
    SubAgent,
    create_deep_agent,
    register_harness_profile,
)
from deepagents.backends import FilesystemBackend
from langchain.tools import tool
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage


OUTPUT_DIR = Path("outputs").resolve()
OUTPUT_BRD = OUTPUT_DIR / "output_brd.md"
FINAL_BRD = OUTPUT_DIR / "final_brd.md"

DEFAULT_OPENAI_MODEL = "gpt-4.1-mini"
DEFAULT_OLLAMA_MODEL = "llama3.1:8b"

WORKSPACE_FILES = [
    "research_notes.md",
    "requirements_analysis.md",
    "draft_brd.md",
    "final_brd.md",
    "output_brd.md",
]

REQUIRED_BRD_SECTIONS = [
    "Business Requirements Document",
    "Document Information",
    "Executive Summary",
    "Business Background",
    "Problem Statement",
    "Business Objectives",
    "Scope",
    "In Scope",
    "Out of Scope",
    "Stakeholders",
    "User Personas",
    "Current Process",
    "Proposed Solution",
    "Functional Requirements",
    "Non-Functional Requirements",
    "Business Rules",
    "Assumptions",
    "Dependencies",
    "Risks and Mitigations",
    "Acceptance Criteria",
    "Success Metrics",
    "Open Questions",
    "Appendix",
]

BRD_FORMAT = """
# Business Requirements Document

    ## 1. Document Information
    | Field | Value |
    | --- | --- |
    | Project Name | |
    | Version | 1.0 |
    | Date | |
    | Prepared By | BRDDeepAgent |

    ## 2. Executive Summary

    ## 3. Business Background

    ## 4. Problem Statement

    ## 5. Business Objectives
    - Objective 1
    - Objective 2
    - Objective 3

    ## 6. Scope
    ### In Scope
    ### Out of Scope

    ## 7. Stakeholders
    | Stakeholder | Role | Need / Interest | Responsibility |
    | --- | --- | --- | --- |
    |  |  |  |  |

    ## 8. User Personas
    | Persona | Description | Key Needs | Pain Points |
    | --- | --- | --- | --- |
    |  |  |  |  |

    ## 9. ### Current Process Flow
    ```flow
    Start -> Current Step 1 -> Current Step 2 -> Current Step 3 -> End
    ```

    ## 10. Proposed Solution
    Describe the proposed solution, system capabilities, automation, workflow changes, reporting improvements, and expected business value.

    ### Proposed Process Flow
    ```flow
    Start -> Proposed Step 1 -> Proposed Step 2 -> Review -> Approval -> End
    ```

    ## 11. Functional Requirements
    | ID | Requirement | Priority | Notes |
    | --- | --- | --- | --- |

    ## 12. Non-Functional Requirements
    Include Performance, Security, Usability, Reliability, Scalability, and Compliance if relevant.

    ## 13. Business Rules

    ## 14. Assumptions

    ## 15. Dependencies

    ## 16. Risks and Mitigations
    | Risk | Impact | Mitigation |
    | --- | --- | --- |

    ## 17. Acceptance Criteria

    ## 18. Success Metrics

    ## 19. Open Questions

    ## 20. Appendix
""".strip()




def _format_duration(seconds: float) -> str:
    """Format a duration in a compact human-readable form."""

    seconds = max(0, int(seconds))
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


@dataclass(slots=True)
class WorkspaceFileState:
    exists: bool
    size_bytes: int = 0
    mtime_ns: int = 0


@dataclass
class RunMonitor:
    """Mutable run status shared by the stream consumer and heartbeat logger."""

    started_at: float = field(default_factory=time.monotonic)
    last_event_at: float = field(default_factory=time.monotonic)
    last_activity_at: float = field(default_factory=time.monotonic)
    active_agent: str = "BRDDeepAgent"
    active_tool: str | None = None
    last_activity: str = "starting"
    event_count: int = 0
    tool_call_count: int = 0
    tool_completed_count: int = 0
    workspace_files: dict[str, WorkspaceFileState] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def note_activity(self, agent_name: str, message: str) -> None:
        with self.lock:
            self.active_agent = agent_name
            self.last_activity = message
            self.last_activity_at = time.monotonic()

    def note_event(self) -> None:
        with self.lock:
            self.event_count += 1
            self.last_event_at = time.monotonic()

    def note_tool_call(self, agent_name: str, tool_name: str) -> None:
        with self.lock:
            self.active_agent = agent_name
            self.active_tool = tool_name
            self.tool_call_count += 1
            self.last_activity = f"started tool {tool_name}"
            self.last_activity_at = time.monotonic()

    def note_tool_completed(self, agent_name: str, tool_name: str) -> None:
        with self.lock:
            self.active_agent = agent_name
            self.active_tool = None
            self.tool_completed_count += 1
            self.last_activity = f"completed tool {tool_name}"
            self.last_activity_at = time.monotonic()

    def heartbeat(self, slow_step_seconds: float) -> str:
        with self.lock:
            now = time.monotonic()
            elapsed = _format_duration(now - self.started_at)
            no_event_for = _format_duration(now - self.last_event_at)
            active = self.active_agent
            if self.active_tool:
                active = f"{active}.{self.active_tool}"
            message = (
                f"Still running. elapsed={elapsed}; no_stream_event_for={no_event_for}; "
                f"events={self.event_count}; tools={self.tool_completed_count}/{self.tool_call_count} completed; "
                f"active={active}; last_activity={self.last_activity}"
            )
            if now - self.last_event_at >= slow_step_seconds:
                message += "; possible wait point: model generation, provider latency, or a long tool/sub-agent step"
            return message


RUN_STARTED_AT = time.monotonic()
CURRENT_RUN_MONITOR: RunMonitor | None = None


def emit(agent_name: str, message: str, *, update_monitor: bool = True) -> None:
    """Print one visible progress line with wall-clock time and run elapsed time."""

    wall_time = datetime.now().strftime("%H:%M:%S")
    elapsed = _format_duration(time.monotonic() - RUN_STARTED_AT)
    print(f"{wall_time} +{elapsed} [{agent_name}] {message}", flush=True)
    if update_monitor and CURRENT_RUN_MONITOR is not None:
        CURRENT_RUN_MONITOR.note_activity(agent_name, message)


def ensure_workspace() -> None:
    """Create the output workspace used by DeepAgents file tools."""

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


# def _clean_html(value: str) -> str:
#     text = html.unescape(value)
#     text = re.sub(r"<[^>]+>", " ", text)
#     text = re.sub(r"\s+", " ", text)
#     return text.strip().encode("ascii", errors="replace").decode("ascii")


# def _clean_bing_url(raw_url: str) -> str:
#     url = html.unescape(raw_url)
#     parsed = urlparse(url)
#     query = parse_qs(parsed.query)
#     encoded_url = query.get("u", [""])[0]

#     if encoded_url.startswith("a1"):
#         payload = encoded_url[2:]
#         payload += "=" * (-len(payload) % 4)
#         try:
#             return base64.urlsafe_b64decode(payload).decode("utf-8")
#         except Exception:  # noqa: BLE001 - malformed redirects should fall back
#             return url

#     return url


# def _clean_duckduckgo_url(raw_url: str) -> str:
#     url = html.unescape(raw_url)
#     parsed = urlparse(url)
#     query = parse_qs(parsed.query)
#     if "uddg" in query:
#         return unquote(query["uddg"][0])
#     return url


# def _bing_search(query: str, max_results: int) -> list[dict[str, str]]:
#     response = requests.get(
#         "https://www.bing.com/search",
#         params={"q": query, "count": max_results},
#         headers={"User-Agent": "Mozilla/5.0"},
#         timeout=12,
#     )
#     response.raise_for_status()

#     pattern = re.compile(
#         r'<li[^>]+class="b_algo"[^>]*>.*?'
#         r"<h2[^>]*>.*?<a[^>]+href=\"(?P<href>[^\"]+)\"[^>]*>"
#         r"(?P<title>.*?)</a>.*?"
#         r"<p[^>]*>(?P<snippet>.*?)</p>",
#         re.DOTALL | re.IGNORECASE,
#     )

#     results: list[dict[str, str]] = []
#     seen_urls: set[str] = set()

#     for match in pattern.finditer(response.text):
#         title = _clean_html(match.group("title"))
#         snippet = _clean_html(match.group("snippet"))
#         url = _clean_bing_url(match.group("href"))

#         if not title or not url or url in seen_urls:
#             continue

#         seen_urls.add(url)
#         results.append({"title": title, "url": url, "snippet": snippet})

#         if len(results) >= max_results:
#             break

#     return results


# def _duckduckgo_search(query: str, max_results: int) -> list[dict[str, str]]:
#     response = requests.get(
#         "https://duckduckgo.com/html/",
#         params={"q": query},
#         headers={"User-Agent": "Mozilla/5.0"},
#         timeout=12,
#     )
#     response.raise_for_status()

#     pattern = re.compile(
#         r'<a[^>]+class="result__a"[^>]+href="(?P<href>[^"]+)"[^>]*>'
#         r"(?P<title>.*?)</a>.*?"
#         r'<a[^>]+class="result__snippet"[^>]*>(?P<snippet>.*?)</a>',
#         re.DOTALL | re.IGNORECASE,
#     )

#     results: list[dict[str, str]] = []
#     seen_urls: set[str] = set()

#     for match in pattern.finditer(response.text):
#         title = _clean_html(match.group("title"))
#         snippet = _clean_html(match.group("snippet"))
#         url = _clean_duckduckgo_url(match.group("href"))

#         if not title or not url or url in seen_urls:
#             continue

#         seen_urls.add(url)
#         results.append({"title": title, "url": url, "snippet": snippet})

#         if len(results) >= max_results:
#             break

#     return results


# @tool
# def web_search(query: str, max_results: int = 4) -> str:
#     """Search the web for concise business or domain context.

#     Args:
#         query: Search query for market, domain, competitor, risk, or compliance context.
#         max_results: Number of summarized results to return. Keep this between 1 and 5.
#     """

#     emit("research_agent", f"Calling web_search(query={query!r}, max_results={max_results})")
#     max_results = max(1, min(int(max_results), 5))
#     search_errors: list[str] = []

#     try:
#         results = _bing_search(query, max_results)
#     except Exception as exc:  # noqa: BLE001 - tools should return useful text
#         search_errors.append(f"Bing: {type(exc).__name__}: {exc}")
#         results = []

#     if not results:
#         try:
#             results = _duckduckgo_search(query, max_results)
#         except Exception as exc:  # noqa: BLE001
#             search_errors.append(f"DuckDuckGo: {type(exc).__name__}: {exc}")

#     if not results:
#         encoded = quote_plus(query)
#         error_text = "\n".join(search_errors) if search_errors else "No parser results."
#         return (
#             "Web search failed. Mark research items as assumptions unless the user provided them.\n"
#             f"{error_text}\n"
#             f"Manual search URL: https://duckduckgo.com/?q={encoded}"
#         )

#     lines = [f"Search query: {query}", "Summarized results:"]
#     for index, item in enumerate(results, start=1):
#         lines.append(f"{index}. {item['title']}")
#         lines.append(f"   URL: {item['url']}")
#         lines.append(f"   Summary: {item['snippet']}")

#     return "\n".join(lines)


def _normalize_heading(value: str) -> str:
    value = re.sub(r"^#+\s*", "", value.strip())
    value = re.sub(r"^\d+[\.\)]\s*", "", value)
    value = re.sub(r"\s+", " ", value)
    return value.lower()


def _find_heading_positions(markdown_content: str) -> list[tuple[str, int]]:
    positions: list[tuple[str, int]] = []
    for match in re.finditer(r"(?m)^(#{1,4})\s+(.+?)\s*$", markdown_content):
        positions.append((_normalize_heading(match.group(2)), match.start()))
    return positions


def _section_body(markdown_content: str, section_name: str) -> str:
    normalized = section_name.lower()
    headings = _find_heading_positions(markdown_content)
    for index, (heading, start) in enumerate(headings):
        if normalized in heading:
            body_start = markdown_content.find("\n", start)
            if body_start == -1:
                return ""
            body_end = headings[index + 1][1] if index + 1 < len(headings) else len(markdown_content)
            return markdown_content[body_start:body_end].strip()
    return ""


@tool
def validate_brd_sections(markdown_content: str) -> str:
    """Validate whether a Markdown BRD contains the required BRD sections.

    Args:
        markdown_content: Complete Markdown BRD content to validate.
    """

    emit("reviewer_agent", "Calling validate_brd_sections")
    normalized_content = markdown_content.lower()
    headings = {heading for heading, _ in _find_heading_positions(markdown_content)}
    missing: list[str] = []
    weak: list[str] = []

    for section in REQUIRED_BRD_SECTIONS:
        section_key = section.lower()
        in_heading = any(section_key in heading for heading in headings)
        in_document = section_key in normalized_content
        if not in_heading and not in_document:
            missing.append(section)
            continue

        body = _section_body(markdown_content, section)
        if section not in {"Business Requirements Document", "Scope"} and body and len(body) < 80:
            weak.append(f"{section}: section is very short")

    if "tbd" in normalized_content or "to be defined" in normalized_content:
        weak.append("Document uses TBD-style placeholders")

    functional_body = _section_body(markdown_content, "Functional Requirements")
    requirement_rows = re.findall(r"(?m)^\|\s*(FR|BR|REQ)-?\d+", functional_body, flags=re.IGNORECASE)
    if functional_body and len(requirement_rows) < 5:
        weak.append("Functional Requirements: include at least five concrete requirement rows")

    acceptance_body = _section_body(markdown_content, "Acceptance Criteria")
    if acceptance_body and len(re.findall(r"(?m)^[-*]\s+|^\d+\.\s+", acceptance_body)) < 5:
        weak.append("Acceptance Criteria: include at least five testable criteria")

    result = {
        "missing_sections": missing,
        "weak_sections": weak,
        "suggested_improvements": [
            "Add any missing required headings exactly as Markdown sections.",
            "Strengthen short sections with business-specific detail.",
            "Keep requirements testable and avoid implementation design.",
            "Use tables for stakeholders, functional requirements, and risks.",
        ],
        "is_complete": not missing,
    }
    return json.dumps(result, indent=2)


def _safe_output_path(filename: str) -> Path:
    clean_name = filename.strip().replace("\\", "/").lstrip("/")
    if not clean_name:
        clean_name = "output_brd.md"

    parts = Path(clean_name).parts
    if any(part == ".." for part in parts):
        raise ValueError("filename must stay inside the outputs workspace")

    return OUTPUT_DIR / Path(*parts)


@tool
def save_final_markdown(filename: str, markdown_content: str) -> str:
    """Save final Markdown content to a file inside the outputs workspace.

    Args:
        filename: Target Markdown filename such as output_brd.md.
        markdown_content: Complete Markdown content to save.
    """

    emit("BRDDeepAgent", f"Calling save_final_markdown(filename={filename!r})")
    target = _safe_output_path(filename)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(markdown_content.strip() + "\n", encoding="utf-8")
    return f"Saved final Markdown to {target}"


@tool
def optional_summarize_notes(long_text: str, max_bullets: int = 12) -> str:
    """Summarize long notes into a short structured bullet list.

    Args:
        long_text: Notes, research, or analysis text to condense.
        max_bullets: Maximum bullet count to return.
    """

    emit("BRDDeepAgent", "Calling optional_summarize_notes")
    max_bullets = max(3, min(int(max_bullets), 20))
    lines = [line.strip() for line in long_text.splitlines() if line.strip()]
    useful_lines: list[str] = []

    for line in lines:
        if line.startswith(("#", "-", "*")) or re.match(r"^\d+[\.\)]\s+", line):
            useful_lines.append(re.sub(r"^#+\s*", "", line))
        elif len(line) > 40:
            useful_lines.append(line)

        if len(useful_lines) >= max_bullets:
            break

    if not useful_lines:
        return "No substantial notes found to summarize."

    return "\n".join(f"- {line[:240]}" for line in useful_lines[:max_bullets])


MAIN_SYSTEM_PROMPT = f"""
        You are BRDDeepAgent, a senior business analyst and multi-agent supervisor.
        Your job is to generate a professional Business Requirements Document in
        Markdown format for the user's topic.

        You must not write the final BRD immediately.

        Required behavior:
        1. First call the todo/planning tool and create a clear todo-style plan.
        2. Delegate focused work to the available sub-agents.
        3. Use research_agent for domain research.
        4. Use business_analyst_agent for requirement extraction.
        5. Use brd_writer_agent for the first complete draft.
        6. Use reviewer_agent for validation and polish.
        7. Use files as working memory. The workspace file paths are:
        - /research_notes.md
        - /requirements_analysis.md
        - /draft_brd.md
        - /final_brd.md
        - /output_brd.md
        8. At the end, read /final_brd.md and call save_final_markdown with
        filename="output_brd.md".

        The final BRD must be clear, structured, practical, and business-friendly.
        Do not turn this into a PRD, technical architecture, or implementation plan.

        Required BRD format:
        {BRD_FORMAT}
""".strip()

RESEARCH_AGENT_PROMPT = """
        You are a focused research sub-agent. Your job is to gather useful business
        and domain context for the BRD topic.

        No external web_search tool is currently enabled in this demo. Use the user's
        topic, common domain knowledge, and clearly marked assumptions. Identify user
        needs, market context, risks, constraints, and relevant background. Do not write
        the BRD.

        Write your findings to /research_notes.md using the filesystem write_file tool.
        Your final response should briefly say what you researched and confirm the file
        path you wrote.
""".strip()

BUSINESS_ANALYST_AGENT_PROMPT = """
        You are a focused business analyst sub-agent. Your job is to convert the topic
        and /research_notes.md into structured business requirements.

        Use read_file to inspect /research_notes.md. Identify objectives, stakeholders,
        scope, assumptions, dependencies, risks, functional requirements,
        non-functional requirements, acceptance criteria, and success metrics.

        Write your structured analysis to /requirements_analysis.md using the filesystem
        write_file tool. Do not write the complete BRD.
""".strip()

BRD_WRITER_AGENT_PROMPT = f"""
        You are a focused BRD writing sub-agent. Your job is to write a complete first
        draft BRD in Markdown using /research_notes.md and /requirements_analysis.md.

        Use read_file to inspect the working notes. Use optional_summarize_notes if the
        notes are too long. Use clear headings, tables, and professional business
        language. Do not skip required sections.

        Write the first draft to /draft_brd.md using the filesystem write_file tool.

        Required BRD format:
        {BRD_FORMAT}
""".strip()

REVIEWER_AGENT_PROMPT = f"""
        You are a senior BRD reviewer. Your job is to review /draft_brd.md for missing
        sections, vague requirements, unclear acceptance criteria, weak assumptions,
        inconsistent scope, and poor formatting.

        Use read_file to inspect /draft_brd.md. Call validate_brd_sections on the draft.
        Then produce a polished final BRD and write it to /final_brd.md using the
        filesystem write_file tool. If helpful, also call save_final_markdown with
        filename="final_brd.md".

        Required BRD format:
        {BRD_FORMAT}
""".strip()


def _env_int(name: str, default: int) -> int:
    """Read a positive integer env var with a safe fallback."""

    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        emit("config", f"Invalid {name}={raw!r}; using {default}")
        return default
    return max(1, value)


def _env_float(name: str, default: float) -> float:
    """Read a positive float env var with a safe fallback."""

    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        emit("config", f"Invalid {name}={raw!r}; using {default}")
        return default
    return max(0.0, value)


def _provider_from_model_string(model_name: str) -> str | None:
    """Return provider from a LangChain provider string like openai:gpt-4.1-mini."""

    if ":" not in model_name:
        return None
    provider = model_name.split(":", 1)[0].strip().lower()
    return provider or None


def _require_openai_api_key() -> None:
    """Fail early with a useful message when OpenAI is selected but no key is set."""

    if os.getenv("OPENAI_API_KEY"):
        return

    raise RuntimeError(
        "OPENAI_API_KEY is not set. Set it before running with OpenAI.\n\n"
        "PowerShell:\n"
        "  $env:OPENAI_API_KEY=\"sk-...\"\n"
        "  python main_openai.py --topic \"Create a BRD for an AI-powered attendance management system for schools.\"\n\n"
        "cmd.exe:\n"
        "  set OPENAI_API_KEY=sk-...\n"
        "  python main_openai.py --topic \"Create a BRD for an AI-powered attendance management system for schools.\""
    )


def _openai_model_string() -> str:
    """Build the LangChain model string for OpenAI."""

    raw_model = os.getenv("OPENAI_MODEL", DEFAULT_OPENAI_MODEL).strip() or DEFAULT_OPENAI_MODEL
    if _provider_from_model_string(raw_model):
        return raw_model
    return f"openai:{raw_model}"


def _build_ollama_timeout() -> Any | None:
    """Build an httpx timeout for Ollama.

    This is only used when DEEPAGENTS_PROVIDER=ollama or DEEPAGENTS_MODEL uses
    an ollama: provider string. OpenAI runs do not import or instantiate Ollama.
    """

    from httpx import Timeout

    raw = os.getenv("OLLAMA_READ_TIMEOUT", "1800").strip().lower()
    if raw in {"none", "off", "disabled", "0"}:
        return None

    try:
        read_timeout = float(raw)
    except ValueError:
        emit("config", f"Invalid OLLAMA_READ_TIMEOUT={raw!r}; using 1800 seconds")
        read_timeout = 1800.0

    return Timeout(
        connect=_env_float("OLLAMA_CONNECT_TIMEOUT", 30.0),
        read=max(60.0, read_timeout),
        write=_env_float("OLLAMA_WRITE_TIMEOUT", 60.0),
        pool=_env_float("OLLAMA_POOL_TIMEOUT", 30.0),
    )


def _build_ollama_model() -> Any:
    """Build a local Ollama chat model only when explicitly requested."""

    from langchain_ollama import ChatOllama

    ollama_model = os.getenv("OLLAMA_MODEL", DEFAULT_OLLAMA_MODEL).strip() or DEFAULT_OLLAMA_MODEL
    timeout = _build_ollama_timeout()
    emit(
        "config",
        "Using Ollama model "
        f"{ollama_model!r}; num_ctx={_env_int('OLLAMA_NUM_CTX', 4096)}; "
        f"num_predict={_env_int('OLLAMA_NUM_PREDICT', 1600)}; "
        f"read_timeout={os.getenv('OLLAMA_READ_TIMEOUT', '1800')}",
    )

    return ChatOllama(
        model=ollama_model,
        temperature=float(os.getenv("OLLAMA_TEMPERATURE", "0.1")),
        num_ctx=_env_int("OLLAMA_NUM_CTX", 4096),
        num_predict=_env_int("OLLAMA_NUM_PREDICT", 1600),
        client_kwargs={"timeout": timeout},
    )


def get_model() -> Any:
    """Return an OpenAI provider string by default, or Ollama when requested.

    Precedence:
    1. DEEPAGENTS_MODEL, for example openai:gpt-4.1-mini.
    2. DEEPAGENTS_PROVIDER=openai with OPENAI_MODEL, default gpt-4.1-mini.
    3. DEEPAGENTS_PROVIDER=ollama with OLLAMA_MODEL.
    """

    model_override = os.getenv("DEEPAGENTS_MODEL", "").strip()
    if model_override:
        provider = _provider_from_model_string(model_override)
        if provider == "openai":
            _require_openai_api_key()
            emit("config", f"Using explicit DEEPAGENTS_MODEL={model_override!r}")
            return model_override
        if provider == "ollama":
            os.environ["OLLAMA_MODEL"] = model_override.split(":", 1)[1]
            return _build_ollama_model()
        if provider:
            emit("config", f"Using explicit DEEPAGENTS_MODEL={model_override!r}")
            return model_override

        selected_provider = os.getenv("DEEPAGENTS_PROVIDER", "openai").strip().lower() or "openai"
        if selected_provider == "openai":
            _require_openai_api_key()
            model_string = f"openai:{model_override}"
            emit("config", f"Using OpenAI model from DEEPAGENTS_MODEL={model_string!r}")
            return model_string
        if selected_provider == "ollama":
            os.environ["OLLAMA_MODEL"] = model_override
            return _build_ollama_model()

    provider = os.getenv("DEEPAGENTS_PROVIDER", "openai").strip().lower() or "openai"
    if provider == "openai":
        _require_openai_api_key()
        model_string = _openai_model_string()
        emit("config", f"Using OpenAI model {model_string!r}")
        return model_string

    if provider == "ollama":
        return _build_ollama_model()

    raise RuntimeError(
        f"Unsupported DEEPAGENTS_PROVIDER={provider!r}. Use 'openai' or 'ollama', "
        "or set DEEPAGENTS_MODEL to a full LangChain provider string."
    )


def register_demo_harness_profile(model: Any) -> None:
    """Disable DeepAgents' auto-added general-purpose sub-agent for this demo."""

    profile = HarnessProfile(
        general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False)
    )
    if isinstance(model, str):
        provider = model.split(":", 1)[0]
        register_harness_profile(provider, profile)
        register_harness_profile(model, profile)
        return

    register_harness_profile("ollama", profile)


def build_subagents() -> list[SubAgent]:
    """Create the four focused BRD sub-agents."""

    research_agent: SubAgent = {
        "name": "research_agent",
        "description": "Researches domain context and writes /research_notes.md.",
        "system_prompt": RESEARCH_AGENT_PROMPT,
        "tools": [optional_summarize_notes],
    }

    business_analyst_agent: SubAgent = {
        "name": "business_analyst_agent",
        "description": "Turns research notes into structured requirements analysis.",
        "system_prompt": BUSINESS_ANALYST_AGENT_PROMPT,
        "tools": [optional_summarize_notes],
    }

    brd_writer_agent: SubAgent = {
        "name": "brd_writer_agent",
        "description": "Writes the first complete BRD draft to /draft_brd.md.",
        "system_prompt": BRD_WRITER_AGENT_PROMPT,
        "tools": [optional_summarize_notes],
    }

    reviewer_agent: SubAgent = {
        "name": "reviewer_agent",
        "description": "Reviews, validates, and polishes the draft BRD.",
        "system_prompt": REVIEWER_AGENT_PROMPT,
        "tools": [validate_brd_sections, save_final_markdown],
    }

    return [
        research_agent,
        business_analyst_agent,
        brd_writer_agent,
        reviewer_agent,
    ]

def build_brd_deep_agent():
    """Build BRDDeepAgent using DeepAgents as the main abstraction."""

    ensure_workspace()
    model = get_model()
    register_demo_harness_profile(model)
    backend = FilesystemBackend(root_dir=OUTPUT_DIR, virtual_mode=True)

    return create_deep_agent(
        model=model,
        tools=[
            # web_search,
            validate_brd_sections,
            save_final_markdown,
            optional_summarize_notes,
        ],
        system_prompt=MAIN_SYSTEM_PROMPT,
        subagents=build_subagents(),
        backend=backend,
        name="BRDDeepAgent",
    )


def build_user_prompt(topic: str) -> str:
    return f"""
Create a complete Business Requirements Document for this topic:

{topic}

Current date: {date.today().isoformat()}

Follow the required workflow:
1. Create the todo plan.
2. Delegate to research_agent.
3. Delegate to business_analyst_agent.
4. Delegate to brd_writer_agent.
5. Delegate to reviewer_agent.
6. Save the final document as /output_brd.md using save_final_markdown.

Keep all intermediate working files in the DeepAgents filesystem workspace.
""".strip()


def _message_identity(message: BaseMessage, fallback: str) -> str:
    message_id = getattr(message, "id", None)
    return str(message_id or fallback)


def _agent_name_from_namespace(namespace: Any) -> str:
    text = "/".join(str(part) for part in namespace) if isinstance(namespace, tuple) else str(namespace)
    for agent_name in [
        "research_agent",
        "business_analyst_agent",
        "brd_writer_agent",
        "reviewer_agent",
    ]:
        if agent_name in text:
            return agent_name
    return "BRDDeepAgent"


def _iter_stream_states(event: Any):
    namespace: Any = ()
    data = event

    if isinstance(event, tuple):
        if len(event) == 2:
            namespace, data = event
        elif len(event) == 3:
            namespace, _mode, data = event

    if isinstance(data, dict) and "messages" in data:
        yield namespace, data
        return

    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, dict) and "messages" in value:
                yield namespace, value


def _short_text(value: Any, max_chars: int = 220) -> str:
    """Return a single-line preview for arbitrary message/tool content."""

    if value is None:
        return ""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=True)
        except TypeError:
            text = str(value)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars] + ("..." if len(text) > max_chars else "")


def _short_args(args: Any) -> str:
    return _short_text(args, max_chars=180)


def _extract_path_from_args(args: Any) -> str:
    if not isinstance(args, dict):
        return "unknown path"
    for key in ("file_path", "path", "filename", "name"):
        value = args.get(key)
        if value:
            return str(value)
    return "unknown path"


def _todo_summary(args: Any) -> str:
    if not isinstance(args, dict):
        return _short_args(args)
    todos = args.get("todos") or args.get("items") or args.get("todo")
    if not isinstance(todos, list):
        return _short_args(args)
    labels: list[str] = []
    for item in todos[:5]:
        if isinstance(item, dict):
            content = item.get("content") or item.get("task") or item.get("title") or item.get("description")
            status = item.get("status")
            labels.append(f"{status}: {content}" if status else str(content))
        else:
            labels.append(str(item))
    suffix = "" if len(todos) <= 5 else f"; +{len(todos) - 5} more"
    return _short_text(" | ".join(labels) + suffix, max_chars=260)


def _tool_start_message(tool_name: str, args: Any) -> str:
    if tool_name == "task" and isinstance(args, dict):
        subagent = args.get("subagent_type") or args.get("agent") or args.get("name") or "unknown_subagent"
        prompt = args.get("description") or args.get("prompt") or args.get("task") or ""
        return f"Delegating to {subagent}: {_short_text(prompt, 180)}"
    if tool_name == "write_todos":
        return f"Planning todos: {_todo_summary(args)}"
    if tool_name in {"write_file", "edit_file"}:
        return f"Writing workspace file {_extract_path_from_args(args)}"
    if tool_name == "read_file":
        return f"Reading workspace file {_extract_path_from_args(args)}"
    if tool_name == "save_final_markdown":
        return f"Saving Markdown {_extract_path_from_args(args)}"
    if tool_name == "validate_brd_sections":
        return "Validating BRD sections"
    if tool_name == "optional_summarize_notes":
        return "Summarizing long notes"
    return f"Calling {tool_name} with {_short_args(args)}"


def _snapshot_file(filename: str) -> WorkspaceFileState:
    path = OUTPUT_DIR / filename
    if not path.exists():
        return WorkspaceFileState(exists=False)
    stat = path.stat()
    return WorkspaceFileState(exists=True, size_bytes=stat.st_size, mtime_ns=stat.st_mtime_ns)


def log_workspace_changes(monitor: RunMonitor, *, initial: bool = False) -> None:
    """Print created/updated/missing workspace file changes that are visible on disk."""

    for filename in WORKSPACE_FILES:
        current = _snapshot_file(filename)
        previous = monitor.workspace_files.get(filename)
        monitor.workspace_files[filename] = current

        if initial or previous == current:
            continue
        if current.exists and previous and not previous.exists:
            emit("workspace", f"{filename} created ({current.size_bytes} bytes)", update_monitor=False)
        elif current.exists and previous and previous.exists:
            if current.size_bytes != previous.size_bytes or current.mtime_ns != previous.mtime_ns:
                emit("workspace", f"{filename} updated ({current.size_bytes} bytes)", update_monitor=False)
        elif not current.exists and previous and previous.exists:
            emit("workspace", f"{filename} removed", update_monitor=False)


def render_stream_logs(
    event: Any,
    seen_tool_calls: set[str],
    seen_tool_messages: set[str],
    seen_ai_messages: set[str],
    monitor: RunMonitor,
    *,
    debug_tool_output: bool = False,
) -> None:
    """Print readable model, tool, and sub-agent activity from LangGraph stream states."""

    for namespace, state in _iter_stream_states(event):
        agent_name = _agent_name_from_namespace(namespace)
        messages = state.get("messages", [])
        if not isinstance(messages, list):
            continue

        for index, message in enumerate(messages):
            if isinstance(message, AIMessage):
                message_id = _message_identity(message, f"{agent_name}-ai-{index}")
                tool_calls = getattr(message, "tool_calls", []) or []

                content_preview = _short_text(getattr(message, "content", ""), max_chars=240)
                if content_preview and message_id not in seen_ai_messages:
                    seen_ai_messages.add(message_id)
                    emit(agent_name, f"Model output: {content_preview}")

                for call in tool_calls:
                    call_id = str(call.get("id") or f"{agent_name}-{index}-{call.get('name')}")
                    if call_id in seen_tool_calls:
                        continue
                    seen_tool_calls.add(call_id)

                    name = call.get("name", "unknown_tool")
                    args = call.get("args", {})
                    monitor.note_tool_call(agent_name, name)
                    emit(agent_name, _tool_start_message(name, args))

            elif isinstance(message, ToolMessage):
                tool_id = _message_identity(message, f"{agent_name}-tool-{index}")
                if tool_id in seen_tool_messages:
                    continue
                seen_tool_messages.add(tool_id)
                tool_name = getattr(message, "name", None) or "tool"
                monitor.note_tool_completed(agent_name, tool_name)

                content = getattr(message, "content", "")
                if debug_tool_output:
                    detail = f": {_short_text(content, max_chars=260)}"
                else:
                    detail = f" ({len(str(content))} chars returned)" if content else ""
                emit(agent_name, f"{tool_name} completed{detail}")

def _stream_worker(
    agent: Any,
    inputs: dict[str, Any],
    config: dict[str, Any],
    output_queue: "queue.Queue[tuple[str, Any]]",
) -> None:
    """Consume the blocking LangGraph stream in a worker so the CLI can heartbeat."""

    try:
        for event in agent.stream(inputs, config=config, stream_mode="values", subgraphs=True):
            output_queue.put(("event", event))
        output_queue.put(("done", None))
    except BaseException as exc:  # noqa: BLE001 - preserve traceback across the worker boundary
        output_queue.put(("error", (exc, traceback.format_exc())))


def run_agent(
    topic: str,
    recursion_limit: int = 80,
    *,
    status_interval: float = 10.0,
    slow_step_seconds: float = 45.0,
    debug_tool_output: bool = False,
) -> dict[str, Any]:
    """Run BRDDeepAgent and stream readable progress logs plus periodic heartbeats."""

    global CURRENT_RUN_MONITOR, RUN_STARTED_AT

    RUN_STARTED_AT = time.monotonic()
    monitor = RunMonitor(started_at=RUN_STARTED_AT, last_event_at=RUN_STARTED_AT, last_activity_at=RUN_STARTED_AT)
    CURRENT_RUN_MONITOR = monitor
    final_state: dict[str, Any] = {}

    try:
        ensure_workspace()
        log_workspace_changes(monitor, initial=True)

        emit("BRDDeepAgent", "Building DeepAgents graph")
        agent = build_brd_deep_agent()
        emit(
            "BRDDeepAgent",
            (
                "Starting run "
                f"recursion_limit={recursion_limit}, "
                f"status_interval={status_interval}s, "
                f"slow_step_seconds={slow_step_seconds}s"
            ),
        )

        seen_tool_calls: set[str] = set()
        seen_tool_messages: set[str] = set()
        seen_ai_messages: set[str] = set()

        inputs = {"messages": [HumanMessage(content=build_user_prompt(topic))]}
        config = {"recursion_limit": recursion_limit}

        events: queue.Queue[tuple[str, Any]] = queue.Queue()
        worker = threading.Thread(
            target=_stream_worker,
            args=(agent, inputs, config, events),
            name="deepagents-stream-worker",
            daemon=True,
        )
        worker.start()

        while True:
            try:
                kind, payload = events.get(timeout=max(0.5, status_interval))
            except queue.Empty:
                log_workspace_changes(monitor)
                emit("status", monitor.heartbeat(slow_step_seconds), update_monitor=False)
                continue

            if kind == "event":
                monitor.note_event()
                render_stream_logs(
                    payload,
                    seen_tool_calls,
                    seen_tool_messages,
                    seen_ai_messages,
                    monitor,
                    debug_tool_output=debug_tool_output,
                )
                log_workspace_changes(monitor)
                for namespace, state in _iter_stream_states(payload):
                    if namespace in ((), None):
                        final_state = state
                continue

            if kind == "done":
                break

            if kind == "error":
                exc, formatted_traceback = payload
                raise RuntimeError(
                    "DeepAgents stream failed. "
                    f"Last status: {monitor.heartbeat(slow_step_seconds)}\n\n{formatted_traceback}"
                ) from exc

        worker.join(timeout=1)
        materialize_output_brd()
        log_workspace_changes(monitor)
        emit("BRDDeepAgent", f"Run completed in {_format_duration(time.monotonic() - monitor.started_at)}")
        return final_state
    finally:
        CURRENT_RUN_MONITOR = None

def materialize_output_brd() -> None:
    """Make sure output_brd.md exists even if the model only wrote final_brd.md."""

    if OUTPUT_BRD.exists():
        return

    if FINAL_BRD.exists():
        emit("BRDDeepAgent", "Saving output_brd.md from final_brd.md")
        shutil.copyfile(FINAL_BRD, OUTPUT_BRD)


def print_output_summary() -> None:
    print("\n===== WORKSPACE FILES =====")
    for filename in WORKSPACE_FILES:
        path = OUTPUT_DIR / filename
        status = "created" if path.exists() else "missing"
        print(f"- {path} [{status}]")

    if OUTPUT_BRD.exists():
        preview = OUTPUT_BRD.read_text(encoding="utf-8")[:1800]
        print("\n===== output_brd.md PREVIEW =====\n")
        print(preview)


def smoke_test() -> None:
    """Validate imports, tools, and agent construction without calling an LLM."""

    ensure_workspace()
    sample_brd = BRD_FORMAT.replace("| Project Name | |", "| Project Name | Sample |")
    validation = validate_brd_sections.invoke({"markdown_content": sample_brd})
    summary = optional_summarize_notes.invoke(
        {
            "long_text": "# Notes\n- One\n- Two\nThis is a longer sentence that should be summarized.",
            "max_bullets": 4,
        }
    )
    agent = build_brd_deep_agent()
    print("Smoke test OK")
    print(f"Agent type: {type(agent).__name__}")
    print("Validation tool output:")
    print(validation)
    print("Summarize tool output:")
    print(summary)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DeepAgents BRD generator learning project")
    parser.add_argument("--topic", help="BRD topic or user request")
    parser.add_argument("--recursion-limit", type=int, default=80, help="LangGraph recursion limit")
    parser.add_argument(
        "--status-interval",
        type=float,
        default=float(os.getenv("DEEPAGENTS_STATUS_INTERVAL", "10")),
        help="Seconds between heartbeat status lines while no stream event is emitted",
    )
    parser.add_argument(
        "--slow-step-seconds",
        type=float,
        default=float(os.getenv("DEEPAGENTS_SLOW_STEP_SECONDS", "45")),
        help="After this many seconds without a stream event, mark the step as a likely wait point",
    )
    parser.add_argument(
        "--debug-tool-output",
        action="store_true",
        help="Print short previews of tool return values in the progress log",
    )
    parser.add_argument(
        "--provider",
        choices=["openai", "ollama"],
        default=os.getenv("DEEPAGENTS_PROVIDER", "openai"),
        help="Model provider to use. Default: openai",
    )
    parser.add_argument(
        "--model",
        help=(
            "Model name or full LangChain provider string. "
            "Examples: gpt-4.1-mini, openai:gpt-4.1-mini, llama3.1:8b"
        ),
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Build the agent and run local tools without invoking the model",
    )
    return parser.parse_args()



def configure_model_from_args(args: argparse.Namespace) -> None:
    """Apply CLI model/provider flags before the DeepAgents app is built."""

    os.environ["DEEPAGENTS_PROVIDER"] = args.provider

    if not args.model:
        return

    raw_model = args.model.strip()
    if not raw_model:
        return

    provider_prefix = _provider_from_model_string(raw_model)
    if provider_prefix:
        os.environ["DEEPAGENTS_MODEL"] = raw_model
        return

    if args.provider == "openai":
        os.environ["OPENAI_MODEL"] = raw_model
        os.environ.pop("DEEPAGENTS_MODEL", None)
        return

    os.environ["OLLAMA_MODEL"] = raw_model
    os.environ.pop("DEEPAGENTS_MODEL", None)

def main() -> int:
    args = parse_args()
    configure_model_from_args(args)

    if args.smoke_test:
        smoke_test()
        return 0

    topic = args.topic or input("Enter BRD topic: ").strip()
    if not topic:
        print("No topic provided.")
        return 1

    try:
        run_agent(
            topic,
            recursion_limit=args.recursion_limit,
            status_interval=args.status_interval,
            slow_step_seconds=args.slow_step_seconds,
            debug_tool_output=args.debug_tool_output,
        )
        print_output_summary()
    except Exception:  # noqa: BLE001 - CLI should show an educational traceback
        print("\n===== ERROR =====")
        print(traceback.format_exc())
        return 1

    return 0

if __name__ == "__main__":
    raise SystemExit(main())
