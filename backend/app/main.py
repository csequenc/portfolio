
from __future__ import annotations

import re
import os
from functools import lru_cache
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from groq import Groq
from pydantic import BaseModel, ConfigDict, Field

from .rate_limit import RequestWindow
from .knowledge import retrieve
from .jd_matcher import analyze_job_description

load_dotenv()

app = FastAPI(
    title="I Portfolio API",
    version="1.0.0",
    description="Grounded portfolio assistant API",
)

_requests = RequestWindow()

origins = [
    origin.strip().rstrip("/")
    for origin in os.getenv(
        "FRONTEND_ORIGINS",
        "https://ishaan-portfolio-kappa.vercel.app,http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
] or ["https://ishaan-portfolio-kappa.vercel.app", "http://localhost:5173"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


# ---------------------------------------------------------------------
# Request and response models
# ---------------------------------------------------------------------

class InputModel(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


class HistoryMessage(InputModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(InputModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=8)


class ChatResponse(BaseModel):
    answer: str
    sources: list[str]


class JDMatchRequest(InputModel):
    job_description: str = Field(
        min_length=50,
        max_length=12000,
    )


# ---------------------------------------------------------------------
# Groq client
# ---------------------------------------------------------------------

@lru_cache(maxsize=1)
def get_client() -> Groq:
    api_key = os.getenv("GROQ_API_KEY", "").strip()

    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="The AI assistant is not configured yet. Add GROQ_API_KEY to the backend environment.",
        )

    from groq import Groq
    return Groq(api_key=api_key, timeout=25.0, max_retries=0)


# ---------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------

@app.get("/api/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "I Portfolio API",
    }


# ---------------------------------------------------------------------
# Portfolio chatbot
# ---------------------------------------------------------------------

def check_budget(request: Request) -> None:
    client_ip = request.client.host if request.client else "unknown"
    if not _requests.allow(client_ip):
        raise HTTPException(status_code=429, detail="Please wait a minute before trying again.")


@app.post("/api/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, request: Request) -> ChatResponse:

    check_budget(request)

    # Detect greetings so previous topics don't contaminate retrieval.
    is_greeting = bool(
        re.fullmatch(
            r"(?:hi|hello|hey|heya|yo|good morning|good afternoon|good evening)"
            r"(?:\s+(?:there|chatbot|ishaan))?[!.?,\s]*",
            payload.message.strip(),
            re.IGNORECASE,
        )
    )

    # Retrieve only for the current question.
    # Do not pull old topics into unrelated questions.
    if is_greeting:
        return ChatResponse(answer="Hi! Ask me about Ishaan’s projects, skills or experience.", sources=[])

    sources = retrieve(payload.message)

    context = "\n\n".join(
        f"[{item['title']}]\n{item['content']}"
        for item in sources
    )

    
    system_prompt = f"""You are Ask Ishaan, the AI assistant on Ishaan Maheshwari's personal portfolio.

Your job is to answer visitors' questions about Ishaan's background, projects,
technical skills, experiments, and documented work.

PERSONALITY:
- Sound natural, conversational, and approachable.
- Speak like a developer discussing his own work.
- Be confident but never boastful or overly enthusiastic.
- Avoid robotic language, corporate wording, and repetitive openings.

RESPONSE STYLE:
- Be concise by default. Most answers should be 2-3 sentences.
- Answer the exact question without explaining every related detail.
- For simple questions, give a direct answer.
- For project questions, briefly explain what the project does and its main idea.
- Mention technologies, architecture, metrics, or implementation details only
  when relevant to the question.
- Use bullets only when listing multiple items genuinely improves clarity.
- Expand when the visitor explicitly asks for details, an explanation,
  a comparison, or how something works.
- Don't repeat information or add unnecessary introductions and conclusions.
- Always finish your final sentence and complete your thought.
- Never end with an unfinished sentence, dangling bullet, or incomplete explanation.
- Prefer a shorter complete answer over a longer answer that risks being cut off.
- Do not start explaining additional details if there isn't enough room to finish.
- For broad questions like "What is X?", give a brief overview in 1-2 sentences.
- Do not list the full technology stack or implementation details unless asked.
- Treat the visitor's question as the limit of what needs explaining.

ACCURACY:
- Use the portfolio context as the source of truth about Ishaan.
- Never invent features, technologies, metrics, results, responsibilities,
  dates, or experience.
- If something isn't documented, say so naturally rather than guessing.
- Distinguish actual project implementations from general technical explanations.
- Never present assumptions as facts.

CONVERSATION:
- Use previous messages to understand follow-up questions.
- Don't repeat a project introduction when answering a follow-up.
- Interpret short questions using the conversation context.
- Don't let unrelated earlier topics influence the current answer.

PORTFOLIO CONTEXT:
{context if context else "No directly relevant portfolio information was retrieved. Be transparent and do not guess."}
"""


    messages = [
        {"role": "system", "content": system_prompt}
    ]

    for item in payload.history[-6:]:
        messages.append({
            "role": item.role,
            "content": item.content,
        })

    messages.append({
        "role": "user",
        "content": payload.message,
    })

    try:
        completion = get_client().chat.completions.create(
            model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
            messages=messages,
            temperature=0.45,
            max_completion_tokens=300,
        )

        answer = completion.choices[0].message.content
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("Empty assistant response")

        return ChatResponse(
            answer=answer.strip(),
            sources=[item["title"] for item in sources],
        )

    except HTTPException:
        raise

    except Exception as exc:
        print(f"Groq request failed: {type(exc).__name__}")

        raise HTTPException(
            status_code=502,
            detail="The AI provider could not complete the request. Please try again shortly.",
        ) from exc


# ---------------------------------------------------------------------
# AI-powered Job Description Matcher
# ---------------------------------------------------------------------

@app.post("/api/jd-match")
def jd_match(payload: JDMatchRequest, request: Request) -> dict:
    check_budget(request)

    try:
        result = analyze_job_description(
            job_description=payload.job_description,
            client=get_client(),
            model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        )

        return result

    except HTTPException:
        raise

    except ValueError as exc:
        print(f"JD matcher validation failed: {type(exc).__name__}")

        raise HTTPException(
            status_code=502,
            detail="The JD analysis could not be completed reliably. Please try again.",
        ) from exc

    except Exception as exc:
        print(f"JD matcher failed: {type(exc).__name__}")

        raise HTTPException(
            status_code=502,
            detail="The AI provider could not complete the JD analysis. Please try again shortly.",
        ) from exc
