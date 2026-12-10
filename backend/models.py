"""
Pydantic models for Siliun Panel.
The UserState schema mirrors the JSON standard defined in the spec:
Webflow CMS, Streamlit/FastAPI backend and Cloudflare KV all speak this shape.
"""
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field


class StateHistoryEntry(BaseModel):
    ts: str
    clarity: float
    rhythm: float
    resonanceScore: float


class UserState(BaseModel):
    userId: str
    email: str
    name: str
    memberPlan: str = "Troton Pro"
    clarity: float = 0
    rhythm: float = 0
    intention: int = 0
    silence: bool = False
    resonanceScore: float = 0
    user_state_ready: bool = False
    last_state_check: Optional[str] = None
    stateHistory: List[StateHistoryEntry] = Field(default_factory=list)
    malakaiAccess: bool = False
    pathsOpened: List[str] = Field(default_factory=list)
    notes: Optional[str] = ""
    signals: List[Dict[str, Any]] = Field(default_factory=list)


class UserCreate(BaseModel):
    userId: str
    email: str
    name: str
    memberPlan: str = "Troton Pro"
    clarity: float = 0
    rhythm: float = 0
    intention: int = 0
    silence: bool = False
    notes: Optional[str] = ""


class StateUpdate(BaseModel):
    clarity: Optional[float] = None
    rhythm: Optional[float] = None
    intention: Optional[int] = None
    silence: Optional[bool] = None


class NoteUpdate(BaseModel):
    note: str


class MessagePayload(BaseModel):
    subject: Optional[str] = None
    body: str
    channel: str = "discord"  # discord | email (email requires a provider to be wired up)


class AuditLogEntry(BaseModel):
    admin: Optional[str] = None
    action: str
    target_user: Optional[str] = None
    details: Optional[Dict[str, Any]] = None


class AgentChatMessage(BaseModel):
    role: str  # "user" | "agent"
    text: str = Field(..., max_length=4000)


class AgentChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    history: List[AgentChatMessage] = Field(default_factory=list)
    # Lecciones aprendidas que guarda el navegador (backend/automejora.py).
    lessons: List[str] = Field(default_factory=list, max_length=40)


class AgentLearnRequest(BaseModel):
    """Una corrección del dueño: el servidor saca la lección y devuelve el estado."""
    state: Dict[str, Any] = Field(default_factory=dict)
    question: str = Field(..., max_length=4000)
    bad_reply: str = Field(..., max_length=4000)
    correction: str = Field(..., max_length=4000)
    new_reply: str = Field("", max_length=4000)


class AgentImproveRequest(BaseModel):
    state: Dict[str, Any] = Field(default_factory=dict)
    force: bool = False
