"""
Investigator Agent

This agent provides final verdict on claims using Google Gemini for high reasoning.
Phase 2: Returns dictionary responses only (no database integration yet).
"""

import json
import re
from typing import Dict, Optional
import requests

from backend.config import get_settings

settings = get_settings()


class InvestigatorAgent:
    """
    Agent responsible for investigating claims and providing final verdicts.
    Uses Gemini for advanced reasoning and analysis.
    """

    def __init__(self):
        """
        Initialize the Investigator Agent with Google Gemini configuration.

        Construction is cheap and side-effect free. No ValueError is raised
        if no Gemini key is configured — callers must check `can_process()`
        or handle the fallback at call time.
        """
        print("[InvestigatorAgent] Initializing Investigator Agent")
        # Use settings for key priority: GEMINI_API_KEY_2 → GEMINI_API_KEY_1 → GEMINI_API_KEY
        keys = settings.gemini_keys
        self.api_key: Optional[str] = keys[0] if keys else None
        self.model_name = settings.GEMINI_MODEL

        if self.api_key:
            print(f"[InvestigatorAgent] Using API key: {self.api_key[:10]}...")
            print(f"[InvestigatorAgent] Using model: {self.model_name}")
        else:
            print("[InvestigatorAgent] No Gemini API key configured — will return fallback data.")

    def can_process(self) -> bool:
        """Return True if a Gemini API key is available for live calls."""
        return self.api_key is not None

    def _call_gemini(self, prompt: str) -> str:
        """
        Call Gemini text model via HTTP and return the first text candidate.
        """
        if not self.api_key:
            raise RuntimeError("Gemini API key not configured")
        print("[InvestigatorAgent] Calling Gemini via HTTP API...")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model_name}:generateContent"
        headers = {"Content-Type": "application/json"}
        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": prompt}
                    ]
                }
            ]
        }
        params = {"key": self.api_key}
        resp = requests.post(url, headers=headers, params=params, json=payload, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        try:
            return data["candidates"][0]["content"]["parts"][0]["text"]
        except Exception:
            # Fallback: return raw JSON string
            return json.dumps(data)

    def _clean_json(self, text: str) -> str:
        """
        Clean JSON text by removing markdown code block wrappers.
        """
        print("[InvestigatorAgent] Cleaning JSON text...")

        # Remove ```json and ``` markers
        cleaned = text.strip()
        cleaned = re.sub(r'^```json\s*', '', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'^```\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned)

        # Trim whitespace
        cleaned = cleaned.strip()

        print(f"[InvestigatorAgent] Cleaned text preview: {cleaned[:100]}...")

        return cleaned

    def investigate(self, claim_text: str, evidence_json: Dict) -> Dict:
        """
        Investigate a claim and provide a final verdict based on evidence.
        """
        print(f"[InvestigatorAgent] Investigating claim: {claim_text[:50]}...")
        print(f"[InvestigatorAgent] Evidence summary:")
        print(f"  - Supporting points: {len(evidence_json.get('supporting_evidence', []))}")
        print(f"  - Refuting points: {len(evidence_json.get('refuting_evidence', []))}")
        print(f"  - Evidence confidence: {evidence_json.get('overall_evidence_confidence', 'N/A')}")

        # Fallback response for any failures
        fallback_response = {
            "verdict": "Unverified",
            "confidence": 0.5,
            "reasoning": "Unable to determine verdict due to insufficient or unclear evidence.",
            "severity": "Medium",
        }
        if settings.DEMO_MODE:
            fallback_response["demo"] = True

        if not self.can_process():
            print("[InvestigatorAgent] No Gemini key — returning fallback verdict")
            return fallback_response

        try:
            # Construct the prompt for high-reasoning analysis
            prompt = f"""You are an expert fact-checker. Analyze the following claim and evidence, then provide a final verdict.

CLAIM:
"{claim_text}"

EVIDENCE GATHERED:

Supporting Evidence:
{json.dumps(evidence_json.get('supporting_evidence', []), indent=2)}

Refuting Evidence:
{json.dumps(evidence_json.get('refuting_evidence', []), indent=2)}

Overall Evidence Confidence: {evidence_json.get('overall_evidence_confidence', 0.5)}

TASK:
Provide your verdict in STRICT JSON format only (no additional text):

{{
  "verdict": "True | False | Misleading | Unverified",
  "confidence": <number between 0.0 and 1.0>,
  "reasoning": "<one short sentence explaining your verdict>",
  "severity": "Low | Medium | High"
}}

GUIDELINES:
- verdict = "True" if claim is factually accurate
- verdict = "False" if claim is factually incorrect
- verdict = "Misleading" if claim contains some truth but misrepresents context
- verdict = "Unverified" if insufficient evidence to determine
- confidence = how certain you are (0.0 = not certain, 1.0 = very certain)
- severity = potential harm if claim is false/misleading (Low/Medium/High)
- reasoning = brief explanation in one sentence

Return ONLY the JSON object, nothing else."""

            print("[InvestigatorAgent] Sending investigation request to Gemini...")

            # Call Gemini API via HTTP
            raw_text = self._call_gemini(prompt)

            print(f"[InvestigatorAgent] Received response ({len(raw_text)} characters)")
            print(f"[InvestigatorAgent] Raw response preview: {raw_text[:150]}...")

            # Clean JSON
            cleaned_text = self._clean_json(raw_text)

            # Parse JSON
            verdict_json = json.loads(cleaned_text)

            # Validate required keys
            required_keys = ["verdict", "confidence", "reasoning", "severity"]
            for key in required_keys:
                if key not in verdict_json:
                    print(f"[InvestigatorAgent] WARNING: Missing required key '{key}'")
                    print("[InvestigatorAgent] Returning fallback response")
                    return fallback_response

            # Validate verdict value
            valid_verdicts = ["True", "False", "Misleading", "Unverified"]
            if verdict_json["verdict"] not in valid_verdicts:
                print(f"[InvestigatorAgent] WARNING: Invalid verdict '{verdict_json['verdict']}'")
                verdict_json["verdict"] = "Unverified"

            # Validate and clamp confidence
            try:
                confidence = float(verdict_json["confidence"])
                verdict_json["confidence"] = max(0.0, min(1.0, confidence))
            except (ValueError, TypeError):
                print("[InvestigatorAgent] WARNING: Invalid confidence value, using 0.5")
                verdict_json["confidence"] = 0.5

            # Validate severity
            valid_severities = ["Low", "Medium", "High"]
            if verdict_json["severity"] not in valid_severities:
                print(f"[InvestigatorAgent] WARNING: Invalid severity '{verdict_json['severity']}'")
                verdict_json["severity"] = "Medium"

            # Ensure reasoning is a string
            if not isinstance(verdict_json["reasoning"], str):
                verdict_json["reasoning"] = str(verdict_json["reasoning"])

            print("[InvestigatorAgent] Investigation complete")
            print(f"[InvestigatorAgent] Verdict: {verdict_json['verdict']}")
            print(f"[InvestigatorAgent] Confidence: {verdict_json['confidence']}")
            print(f"[InvestigatorAgent] Severity: {verdict_json['severity']}")
            print(f"[InvestigatorAgent] Reasoning: {verdict_json['reasoning'][:80]}...")

            return verdict_json

        except json.JSONDecodeError as e:
            print(f"[InvestigatorAgent] ERROR: JSON parsing failed: {str(e)}")
            print(f"[InvestigatorAgent] Problematic text: {cleaned_text[:200]}...")
            print("[InvestigatorAgent] Returning fallback response")
            return fallback_response

        except Exception as e:
            print(f"[InvestigatorAgent] ERROR during investigation: {str(e)}")
            print("[InvestigatorAgent] Returning fallback response")
            return fallback_response

    def process(self, claim_text: str, evidence_json: Dict) -> Dict:
        """
        Process a claim investigation.

        This is the main method that orchestrates the investigation workflow.

        Args:
            claim_text (str): The claim to investigate
            evidence_json (Dict): Evidence from ResearchAgent

        Returns:
            Dict: Final verdict with verdict, confidence, reasoning, and severity
        """
        print(f"[InvestigatorAgent] Processing investigation for: {claim_text[:50]}...")

        # Call investigate to get the final verdict
        result = self.investigate(claim_text, evidence_json)

        print("[InvestigatorAgent] Investigation processing complete")

        return result
