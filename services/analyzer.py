import re
from domain.models import PromptRequest, PromptAnalysis
from services.utils import normalize_whitespace

class HeuristicPromptAnalyzer:
    TASK_PATTERNS = {
        "software_build": [
            r"\bcode\b", r"\bpython\b", r"\bapi\b", r"\bdebug\b", r"\bapp\b",
            r"\bprogram\b", r"\bscript\b", r"\bwebsite\b", r"\bagent\b", r"\bchatbot\b",
        ],
        "marketing_copy": [
            r"\bmarketing\b", r"\bad\b", r"\bemail\b", r"\bcampaign\b",
            r"\bcopy\b", r"\bsales\b", r"\blanding page\b",
        ],
        "research_analysis": [
            r"\bresearch\b", r"\banalyze\b", r"\bcompare\b",
            r"\breport\b", r"\bsummary\b", r"\bbenchmark\b",
        ],
        "education_tutoring": [
            r"\bexplain\b", r"\bteach\b", r"\blearn\b",
            r"\btutorial\b", r"\bstep by step\b",
        ],
        "planning_strategy": [
            r"\bplan\b", r"\broadmap\b", r"\bstrategy\b",
            r"\bworkflow\b", r"\bprocess\b", r"\bproject\b",
        ],
        "business_operations": [
            r"\bproposal\b", r"\bclient\b", r"\bdocument\b",
            r"\bresume\b", r"\bpolicy\b", r"\bstandard operating procedure\b",
        ],
    }

    LEVEL_BADGE = {
        "basic": "⚪",
        "intermediate": "🔵",
        "advanced": "🟣",
        "expert": "💎"
    }

    LEVEL_LABEL = {
        "basic": "Basic",
        "intermediate": "Structured",
        "advanced": "Advanced",
        "expert": "Expert"
    }

    LEVEL_SUGGESTED_MODE = {
        "basic": "auto",
        "intermediate": "auto",
        "advanced": "pro",
        "expert": "architect"
    }

    GTM_KEYWORD_PATTERNS = [
        r"\blaunch\b", r"\bcampaign\b", r"\bgo-?to-?market\b", r"\bgtm\b",
        r"\bbrand\b", r"\binfluencer\b", r"\bmeta ads?\b", r"\bfacebook ads?\b",
        r"\bamazon\b", r"\bpositioning\b", r"\bcompetitor", r"\bconversion\b",
        r"\bmessaging\b", r"\bproduct launch\b", r"\bcpc\b", r"\broas\b",
        r"\bacquisition\b",
    ]

    DOMAIN_PATTERNS = {
        "healthcare": [r"\bhealth\b", r"\bmedical\b", r"\bpatient\b", r"\bdoctor\b"],
        "legal": [r"\blegal\b", r"\bcontract\b", r"\blaw\b", r"\bpolicy\b"],
        "finance": [r"\bfinance\b", r"\binvest\b", r"\bbudget\b", r"\bmoney\b"],
        "education": [r"\bschool\b", r"\bstudent\b", r"\bteacher\b", r"\bexam\b"],
        "ecommerce": [r"\becommerce\b", r"\bproduct\b", r"\bcustomer\b", r"\bstore\b"],
        "software": [r"\bsoftware\b", r"\bapp\b", r"\bapi\b", r"\bdeveloper\b"],
    }

    def analyze(self, request: PromptRequest) -> PromptAnalysis:
        sanitized = self._sanitize_input(request.raw_prompt)
        normalized_goal = normalize_whitespace(sanitized)
        task_type = self._infer_task_type(normalized_goal)
        domain = request.domain or self._infer_domain(normalized_goal)
        output_format = request.output_format or self._infer_output_format(normalized_goal)
        tone = request.tone or self._infer_tone(normalized_goal, task_type)
        missing_fields = self._find_missing_fields(request, output_format, task_type)
        risk_flags = self._find_risk_flags(domain, normalized_goal)
        clarifying_questions = self._build_clarifying_questions(
            request=request,
            task_type=task_type,
            output_format=output_format,
            risk_flags=risk_flags,
        )
        quality_focus = self._build_quality_focus(task_type, output_format, risk_flags, request)
        complexity_level = self._detect_complexity_level(normalized_goal, request)

        golden_keywords = self._extract_critical_terms(request.raw_prompt)

        return PromptAnalysis(
            normalized_goal=normalized_goal,
            task_type=task_type,
            domain=domain,
            output_format=output_format,
            tone=tone,
            missing_fields=missing_fields,
            risk_flags=risk_flags,
            clarifying_questions=clarifying_questions,
            quality_focus=quality_focus,
            complexity_level=complexity_level,
            golden_keywords=golden_keywords,
        )

    def _extract_critical_terms(self, prompt: str) -> list[str]:
        """
        v2.2.0 -- Golden Keyword Extraction.

        Identifies terms that MUST survive compression:
        - Domain jargon & proper nouns (CamelCase, ALL_CAPS)
        - Technical identifiers (api_key, snake_case tokens)
        - Regulatory / compliance keywords (HIPAA, GDPR, SOC2, etc.)
        - Numeric constraints (rate limits, percentages, SLAs)
        - Explicit constraint words that appear in the prompt (must, never, only)
        """
        keywords: list[str] = []

        # 1. Regulatory / compliance keywords (static list)
        COMPLIANCE_TERMS = {
            "hipaa", "gdpr", "pci", "soc2", "sox", "ccpa", "iso27001",
            "ferpa", "glba", "fisma", "nist", "owasp", "phi", "pii",
        }
        lowered = prompt.lower()
        for term in COMPLIANCE_TERMS:
            if term in lowered:
                keywords.append(term.upper())

        # 2. CamelCase / PascalCase proper nouns (e.g. OpenAI, FastAPI, PostgreSQL)
        camel_pattern = re.compile(r"\b[A-Z][a-z]+(?:[A-Z][a-z]+)+\b")
        keywords.extend(camel_pattern.findall(prompt))

        # 3. ALL_CAPS identifiers (e.g. API_KEY, MAX_RETRIES)
        caps_pattern = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
        keywords.extend(caps_pattern.findall(prompt))

        # 4. snake_case technical tokens (e.g. rate_limit, auth_token)
        snake_pattern = re.compile(r"\b[a-z][a-z0-9]+(?:_[a-z][a-z0-9]+)+\b")
        keywords.extend(snake_pattern.findall(prompt))

        # 5. Numeric constraints (e.g. 99.9%, 500ms, $5000, 35-45%)
        numeric_pattern = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:%|ms|s|px|rpm|rps|k|\$|usd|inr)?\b", re.IGNORECASE)
        for match in numeric_pattern.findall(prompt):
            val = match.strip()
            if val and val not in {"0", "1"}:  # skip trivial numbers
                keywords.append(val)

        # 6. Constraint-bearing sentences: extract the subject noun after must/never/only/avoid
        constraint_pattern = re.compile(
            r"\b(?:must|never|only|avoid|do not|don't|require|ensure)\s+([\w\-]+)",
            re.IGNORECASE,
        )
        for match in constraint_pattern.finditer(prompt):
            keywords.append(match.group(1))

        # Deduplicate and normalise, preserving original casing
        seen: set[str] = set()
        result: list[str] = []
        for kw in keywords:
            key = kw.lower().strip()
            if key and key not in seen and len(key) > 2:
                seen.add(key)
                result.append(kw.strip())

        return result

    def _sanitize_input(self, prompt: str) -> str:
        """
        Strips PI-specific headers (Role, Primary Objective, Constraints, etc.)
        if the prompt appears to be a previously generated Prompt Intelligence result.
        """
        # Block starters that suggest this is a structured PI result
        pi_patterns = [
            r"You are (?:a|an)\s+.*?\s+working inside AI chatbot\.",
            r"Primary objective:\s*",
            r"Context:\s*",
            r"- Domain:.*",
            r"- Target audience:.*",
            r"- Background notes:.*",
            r"Go-to-market and positioning:\s*",
            r"Trade-offs and priorities \(non-negotiable\):\s*",
            r"Constraints:\s*",
            r"- Tone:.*",
            r"- Output format:.*",
            r"- Hard requirements:.*",
            r"- Risk handling:.*",
            r"Assumptions to decisions:\s*",
            r"Measurable outputs:\s*",
            r"Working process:\s*",
            r"Quality bar:\s*",
            r"Architectural reasoning:\s*",
            r"UI Requirements:\s*"
        ]
        
        lines = prompt.splitlines()
        cleaned_lines = []
        for line in lines:
            is_header = any(re.match(p, line.strip(), re.IGNORECASE) for p in pi_patterns)
            if not is_header:
                cleaned_lines.append(line)
        
        return "\n".join(cleaned_lines).strip()

    def _detect_complexity_level(self, prompt: str, request: PromptRequest) -> str:
        """
        Detects the complexity level of a prompt using a signal-scoring system.
        Counts matched indicators per level and picks the highest.

        Levels:
         - basic:        < 20 words, no structure, no constraints
         - intermediate: mentions tools/frameworks, instructions, basic structure
         - advanced:     has constraints, output formats, assumptions, priorities
         - expert:       has system components, logic flow, trade-offs, metrics, scope
        """
        word_count = len(prompt.split())
        lowered = prompt.lower()
        has_structure = "\n" in prompt or "- " in prompt or "1." in prompt
        has_constraints = len(request.constraints) > 0 or "must" in lowered or "avoid" in lowered

        scores = {"expert": 0, "advanced": 0, "intermediate": 0, "basic": 0}

        # ── Expert signals ──────────────────────────────────────────
        expert_keywords = [
            "trade-off", "trade-offs", "tradeoffs", "metric", "metrics",
            "scope", "boundaries", "system component", "architecture",
            "deterministic", "decomposition", "non-negotiable",
            "logic flow", "verification", "acceptance criteria",
            "in-scope", "out-of-scope", "success criteria", "boundary",
        ]
        expert_hits = sum(1 for k in expert_keywords if k in lowered)
        if expert_hits >= 3:
            scores["expert"] += 5
        elif expert_hits >= 1:
            scores["expert"] += 2

        # ── Advanced signals ────────────────────────────────────────
        advanced_keywords = [
            "constraint", "constraints", "assumption", "assumptions",
            "output format", "rule", "rules", "priority", "priorities",
            "measurable", "checklist", "quality bar", "limit", "restriction",
        ]
        advanced_hits = sum(1 for k in advanced_keywords if k in lowered)
        if has_constraints:
            advanced_hits += 1
        if advanced_hits >= 2:
            scores["advanced"] += 4
        elif advanced_hits >= 1:
            scores["advanced"] += 2

        # ── Intermediate signals ────────────────────────────────────
        intermediate_keywords = [
            "react", "python", "api", "database", "tailwind", "framework",
            "component", "node", "docker", "typescript", "css", "html",
            "backend", "frontend", "endpoint", "webhook", "firebase",
            "supabase", "next.js", "vite", "django", "fastapi", "instruction",
        ]
        intermediate_hits = sum(1 for k in intermediate_keywords if k in lowered)
        if has_structure:
            intermediate_hits += 1
        if intermediate_hits >= 2:
            scores["intermediate"] += 5
        elif intermediate_hits >= 1:
            scores["intermediate"] += 3

        # ── Basic signals (inverse -- short + vague) ─────────────────
        if word_count < 20 and not has_structure and not has_constraints:
            scores["basic"] += 2
        if word_count < 8:
            scores["basic"] += 3

        # ── Resolve: pick highest, break ties toward higher level ────
        level_order = ["expert", "advanced", "intermediate", "basic"]
        best_level = max(level_order, key=lambda lvl: scores[lvl])

        # Guard: even if keywords matched, a very short prompt can't be expert
        if best_level in ("expert", "advanced") and word_count < 12:
            best_level = "intermediate" if word_count >= 6 else "basic"
        
        # Final fallback: if no signals at all, it's basic
        if sum(scores.values()) == 0:
            best_level = "basic"

        return best_level

    def _infer_task_type(self, prompt: str) -> str:
        lowered = prompt.lower()
        for task_type, patterns in self.TASK_PATTERNS.items():
            if any(re.search(pattern, lowered) for pattern in patterns):
                return task_type
        return "general_assistance"

    def _infer_domain(self, prompt: str) -> str:
        lowered = prompt.lower()
        for domain, patterns in self.DOMAIN_PATTERNS.items():
            if any(re.search(pattern, lowered) for pattern in patterns):
                return domain
        return "general"

    def _infer_output_format(self, prompt: str) -> str:
        lowered = prompt.lower()
        format_patterns = {
            "step-by-step guide": [r"\bstep by step\b", r"\bprocedure\b", r"\bguide\b"],
            "table": [r"\btable\b"],
            "json": [r"\bjson\b"],
            "email draft": [r"\bemail\b"],
            "code": [r"\bcode\b", r"\bpython\b", r"\bscript\b"],
            "bullet list": [r"\bbullet\b", r"\blist\b"],
            "report": [r"\breport\b", r"\bsummary\b"],
        }

        for output_format, patterns in format_patterns.items():
            if any(re.search(pattern, lowered) for pattern in patterns):
                return output_format
        return "structured answer"

    def _infer_tone(self, prompt: str, task_type: str) -> str:
        lowered = prompt.lower()
        tone_patterns = {
            "professional": [r"\bprofessional\b", r"\bformal\b"],
            "friendly": [r"\bfriendly\b", r"\bcasual\b"],
            "persuasive": [r"\bpersuasive\b", r"\bsales\b", r"\bmarketing\b"],
            "technical": [r"\btechnical\b", r"\bdetailed\b"],
            "educational": [r"\bteach\b", r"\bexplain\b", r"\blearn\b"],
        }

        for tone, patterns in tone_patterns.items():
            if any(re.search(pattern, lowered) for pattern in patterns):
                return tone

        default_tones = {
            "software_build": "technical",
            "marketing_copy": "persuasive",
            "education_tutoring": "educational",
            "research_analysis": "analytical",
        }
        return default_tones.get(task_type, "clear and professional")

    def _is_gtm_intent(self, request: PromptRequest, task_type: str) -> bool:
        if task_type in ("marketing_copy", "planning_strategy"):
            return True
        lowered = request.raw_prompt.lower()
        return any(re.search(pattern, lowered) for pattern in self.GTM_KEYWORD_PATTERNS)

    def _find_missing_fields(self, request: PromptRequest, output_format: str, task_type: str) -> list[str]:
        missing = []
        if not request.audience.strip():
            missing.append("target audience")
        if not request.context_notes:
            missing.append("business or background context")
        if not request.constraints:
            missing.append("constraints or things to avoid")
        if not request.output_format.strip() and output_format == "structured answer":
            missing.append("desired output format")
        if self._is_gtm_intent(request, task_type):
            if not (request.competitive_context or "").strip():
                missing.append("competitive context (market saturation, competitors, positioning)")
            if not (request.channel_focus or "").strip():
                missing.append("channel focus (channels to prioritize)")
            if not (request.budget_resources or "").strip():
                missing.append("budget or resource constraints")
            if not (request.differentiation or "").strip():
                missing.append("differentiation or unique value proposition")
        return missing

    def _find_risk_flags(self, domain: str, prompt: str) -> list[str]:
        flags = []
        if domain in {"healthcare", "legal", "finance"}:
            flags.append("high-stakes domain")
        if "personal data" in prompt.lower() or "confidential" in prompt.lower():
            flags.append("sensitive data")
        return flags

    def _build_clarifying_questions(
        self,
        request: PromptRequest,
        task_type: str,
        output_format: str,
        risk_flags: list[str],
    ) -> list[str]:
        questions = []

        if not request.audience.strip():
            questions.append("Who is the exact target audience for this prompt output?")
        if not request.context_notes:
            questions.append("What background context should the chatbot know before answering?")
        if not request.constraints:
            questions.append("What must the answer include, and what should it avoid?")
        if not request.output_format.strip():
            questions.append(
                f"Should the final answer be a {output_format}, a table, JSON, or something else?"
            )

        task_specific = {
            "software_build": "Should the chatbot return architecture, code, testing steps, or all three?",
            "marketing_copy": "What action should the audience take after reading the answer?",
            "research_analysis": "Do you want a short summary, a comparison, or a decision recommendation?",
            "education_tutoring": "What is the learner's current level: beginner, intermediate, or advanced?",
            "planning_strategy": "What timeline, resources, or business goal should the plan optimize for?",
        }

        if task_type in task_specific:
            questions.append(task_specific[task_type])

        if risk_flags:
            questions.append(
                "Should the assistant keep the response educational and avoid definitive professional advice?"
            )

        if self._is_gtm_intent(request, task_type):
            if not (request.competitive_context or "").strip():
                questions.append(
                    "Is the market saturated or open? Who are the main competitors or archetypes (e.g. premium vs budget)?"
                )
            if not (request.channel_focus or "").strip():
                questions.append(
                    "Which channels matter most for this initiative (e.g. Meta, Amazon, influencer, SEO)?"
                )
            if not (request.budget_resources or "").strip():
                questions.append(
                    "What budget, team size, or time constraints apply (e.g. $5k vs $100k launch)?"
                )
            if not (request.differentiation or "").strip():
                questions.append(
                    "What makes this product or offer meaningfully different for messaging and conversion?"
                )

        return questions[:10]

    def _build_quality_focus(
        self,
        task_type: str,
        output_format: str,
        risk_flags: list[str],
        request: PromptRequest,
    ) -> list[str]:
        focus = [
            "make the task objective explicit",
            "give enough context so the chatbot does not guess",
            f"force a clear output structure as a {output_format}",
            "ask for actionable next steps instead of generic advice",
            "force explicit trade-offs when goals conflict (priorities, what wins)",
            "force named assumptions and tie each to a concrete decision in the answer",
            "force measurable success criteria or an acceptance checklist the user can verify",
        ]

        if task_type == "software_build":
            focus.append("require implementation details, edge cases, and testing notes")
        if task_type == "marketing_copy":
            focus.append("anchor the message to audience pain points and a clear CTA")
        if risk_flags:
            focus.append("request careful language, assumptions, and risk-aware guidance")
        if self._is_gtm_intent(request, task_type):
            focus.append(
                "tie recommendations to competitive positioning and differentiation, not generic platitudes"
            )
            focus.append("scope work to prioritized channels and the stated budget or resource band")

        return focus
