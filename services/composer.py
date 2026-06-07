import textwrap
import re
from domain.models import PromptRequest, PromptAnalysis, PromptVariant
from services.utils import indefinite_article, normalize_whitespace

UI_REQUIREMENTS_HEADER = "UI Requirements:"
UI_REQUIREMENTS_BLOCK = "\n".join(
    [
        UI_REQUIREMENTS_HEADER,
        "- Framework: React + Tailwind + shadcn/ui",
        "- Pages: Home, Category, Product Detail, Cart, Checkout",
        "- Design: Inspired by Amazon + Apple (clean + conversion-focused)",
        "- Grid: 12-column responsive system",
        "- Mobile-first (375px -> 1440px)",
        "- Performance: LCP < 2.5s",
    ]
)

def has_ui_requirements_block(prompt_text: str) -> bool:
    return UI_REQUIREMENTS_HEADER.lower() in (prompt_text or "").lower()

def strip_ui_requirements_block(prompt_text: str) -> str:
    source = prompt_text or ""
    pattern = re.compile(
        r"UI Requirements:\s*(?:-\s.*(?:\n|$)\s*)+",
        flags=re.IGNORECASE,
    )
    cleaned = pattern.sub("", source)
    return normalize_whitespace(cleaned) if "\n" not in source else cleaned.strip()

def should_include_ui_requirements(request: PromptRequest, analysis: PromptAnalysis) -> bool:
    if request.force_ui_requirements:
        return True
    combined = " ".join(
        [
            request.raw_prompt or "",
            request.output_format or "",
            request.domain or "",
            analysis.domain or "",
            analysis.task_type or "",
        ]
    ).lower()
    ui_patterns = [
        r"\bwebsite\b", r"\bweb app\b", r"\becommerce\b", r"\bonline store\b",
        r"\blanding page\b", r"\bproduct page\b", r"\bcheckout\b", r"\bui\b", r"\bux\b",
    ]
    return any(re.search(pattern, combined) for pattern in ui_patterns)

class PromptComposer:
    TASK_ROLE_MAP = {
        "software_build": "senior software engineer and prompt architect",
        "marketing_copy": "conversion copywriter and prompt architect",
        "research_analysis": "research analyst and prompt architect",
        "education_tutoring": "teacher and prompt architect",
        "planning_strategy": "strategy consultant and prompt architect",
        "business_operations": "operations specialist and prompt architect",
        "general_assistance": "expert assistant and prompt architect",
    }

    def compose_best_prompt(self, request: PromptRequest, analysis: PromptAnalysis) -> str:
        role = self.TASK_ROLE_MAP.get(analysis.task_type, self.TASK_ROLE_MAP["general_assistance"])
        article = indefinite_article(role)
        context_lines = request.context_notes or [
            "No extra background was provided, so use reasonable assumptions and state them clearly."
        ]
        constraint_lines = request.constraints or [
            "Avoid vague filler.",
            "Keep the answer practical and outcome-focused.",
        ]

        risk_line = (
            "Treat this as a high-care task: state assumptions clearly and avoid overconfident claims."
            if analysis.risk_flags
            else "Use a practical, business-friendly standard of accuracy and clarity."
        )

        cc = (request.competitive_context or "").strip()
        ch = (request.channel_focus or "").strip()
        bud = (request.budget_resources or "").strip()
        diff = (request.differentiation or "").strip()
        gtm_competitive = cc or (
            "Not provided -- state assumptions: name likely competitor archetypes (e.g. premium vs budget), "
            "whether the market reads as saturated or open, and implications for positioning."
        )
        gtm_channels = ch or (
            "Not provided -- name primary and secondary channels; do not spread effort evenly across every channel."
        )
        gtm_budget = bud or (
            "Not provided -- state a realistic budget or resource band (e.g. $5k vs $100k launch) and narrow scope accordingly."
        )
        gtm_diff = diff or (
            "Not provided -- force one clear differentiation angle (why this product or offer) for messaging and conversion."
        )

        quality_lines = "\n        ".join(f"- {item}" for item in analysis.quality_focus)
        
        architect_vision = ""
        if request.target_mode == "architect":
            architect_vision = """
        Additional architectural constraints:
        - Consider scalability, failure modes, and trade-offs.
        - Evaluate 2 alternative patterns before deciding.
        - Focus on separation of concerns.
            """

        ui_requirements_section = ""
        if should_include_ui_requirements(request, analysis):
            ui_requirements_section = f"\n\n        {UI_REQUIREMENTS_BLOCK.replace(chr(10), chr(10) + '        ')}"

        cleaned_goal = strip_ui_requirements_block(analysis.normalized_goal) or analysis.normalized_goal
        prompt = f"""
        You are {article} {role} working inside {request.chatbot_name}.

        Primary objective:
        {cleaned_goal}

        Context:
        - Domain: {analysis.domain}
        - Target audience: {request.audience or "General audience unless clarified"}
        - Background notes:
          {self._format_indented_lines(context_lines)}

        Go-to-market and positioning:
        - Competitive landscape: {gtm_competitive}
        - Channel focus: {gtm_channels}
        - Budget and resources: {gtm_budget}
        - Differentiation: {gtm_diff}

        Trade-offs and priorities (non-negotiable):
        - If goals conflict (speed vs depth, breadth vs precision, creativity vs compliance), state the trade-off explicitly.
        - Rank what matters most for this task (e.g. correctness first, then completeness, then brevity) and follow that order.

        Constraints:
        - Tone: {analysis.tone}
        - Output format: {analysis.output_format}
        - Hard requirements:
          {self._format_indented_lines(constraint_lines)}
        - Risk handling: {risk_line}
        {ui_requirements_section}
        {architect_vision}

        Assumptions to decisions:
        - List explicit assumptions where information is missing; do not hide guesses.
        - For each assumption, state one concrete decision or output choice that follows from it.
        - If an assumption is wrong, say what would change in the deliverable.

        Measurable outputs:
        - Define success in checkable terms: metrics, acceptance criteria, or a short verification checklist.
        - Prefer specific thresholds, counts, or yes/no checks over vague quality claims.

        Working process:
        1. Resolve trade-offs using the priority order above.
        2. List assumptions and map each to a decision before the main answer.
        3. Solve the request in a logical order instead of giving generic advice.
        4. Make the answer specific to the audience, domain, and objective.
        5. End with measurable next steps or a checklist the user can run against the output.

        Quality bar:
        {quality_lines}

        If there is not enough information to produce a strong answer, ask up to 3 short clarifying questions first.
        Otherwise, deliver the best possible final answer directly.
        """

        return textwrap.dedent(prompt).strip()

    def compose_variants(
        self,
        best_prompt: str,
        request: PromptRequest,
        analysis: PromptAnalysis,
    ) -> list[PromptVariant]:
        precision_prompt = (
            f"{best_prompt}\n\n"
            "Additional instruction:\n"
            "Prioritize accuracy, explicit assumptions, and a tightly structured response."
        )

        creative_prompt = (
            f"{best_prompt}\n\n"
            "Additional instruction:\n"
            "Generate 3 distinct solution options, compare them briefly, then recommend the strongest one."
        )

        execution_prompt = (
            f"{best_prompt}\n\n"
            "Additional instruction:\n"
            "Return the answer as something the user can execute in the real world today: include steps, risks, and success checks."
        )

        return [
            PromptVariant(
                name="precision",
                use_case="Best when the output must be reliable, scoped, and easy to review.",
                prompt=precision_prompt,
            ),
            PromptVariant(
                name="creative",
                use_case="Best when the user wants options, ideation, or stronger originality.",
                prompt=creative_prompt,
            ),
            PromptVariant(
                name="execution",
                use_case="Best when the answer should turn into an action plan or working process.",
                prompt=execution_prompt,
            ),
        ]

    def _format_indented_lines(self, lines: list[str]) -> str:
        return "\n          ".join(f"- {line}" for line in lines)
