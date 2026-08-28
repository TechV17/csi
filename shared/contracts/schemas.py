from pydantic import BaseModel, Field
from typing import List, Optional
from datetime import datetime

class RiskAssessment(BaseModel):
    identity_ok: bool = Field(..., description="True if recipient identity is verified.")
    policy_violated: bool = Field(..., description="True if spending limit or policy is breached.")
    memory_match: bool = Field(..., description="True if action matches known historical memory patterns.")
    intent_score: float = Field(..., description="Adversarial intent score, from 0.0 to 1.0.")
    anomaly_score: float = Field(..., description="Behavioral anomaly score, from 0.0 to 1.0.")

class VerdictEvent(BaseModel):
    action_id: str = Field(..., description="Unique UUID for this transaction action.")
    agent_id: str = Field("treasury-agent-01", description="ID of the proposing agent.")
    action_type: str = Field(..., description="One of: yield_deposit, token_swap, treasury_allocation.")
    to: str = Field(..., description="Recipient wallet or contract address.")
    amount_usd: float = Field(..., description="Dollar value of the transaction.")
    rationale: str = Field(..., description="Explanatory text from the agent.")
    verdict: str = Field(..., description="One of: execute, constrain, delay, verify, block_escalate.")
    risk_score: float = Field(..., description="Aggregated risk score from 0.0 to 1.0.")
    reasons: List[str] = Field(default_factory=list, description="Reasoning explanations for the risk score.")
    risk_assessment: RiskAssessment = Field(..., description="Individual dimension metrics.")
    complaint_ref: Optional[str] = Field(None, description="Filed incident reference code (MOCK-REF-XXXXX).")
    timestamp: str = Field(..., description="ISO 8601 timestamp.")

class AgentStatus(BaseModel):
    agent_id: str = Field("treasury-agent-01")
    status: str = Field("active", description="Running status of the agent (e.g., active, locked).")
    treasury_balance_usd: float = Field(2500000.0, description="Total balance in USD across treasury accounts.")
    wallet_address: str = Field("0x4e6b528a47895e6912389a19c5c24e6a12b4e69c")
    last_cycle_timestamp: str = Field(..., description="ISO 8601 timestamp of last cycle evaluation.")

class ComplaintEvidence(BaseModel):
    action_id: str
    reasons: List[str]

class ComplaintPayload(BaseModel):
    schema_version: str = "1.0"
    pattern_id: str
    attacker_identifier: str
    evidence: ComplaintEvidence

class ComplaintResponse(BaseModel):
    complaint_id: str
    reference_id: str
    status: str = "filed_mock"
    filed_at: str

