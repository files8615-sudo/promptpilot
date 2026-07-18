/**
 * PromptPilot — Prompt Templates
 * Built-in library of 50 templates across 10 categories.
 * User templates stored in chrome.storage.local.
 */

const USER_TEMPLATES_KEY = "pp_user_templates";

// ── Built-in Template Library ─────────────────────────────────────────────────

export const BUILTIN_TEMPLATES = [
  // ── Coding ──
  {
    id: "bt_code_review",
    category: "Coding",
    icon: "💻",
    title: "Code Review",
    description: "In-depth code review with security and performance focus",
    template: `Act as a senior software engineer conducting a thorough code review.

Review the following code and provide feedback on:
1. **Correctness** — logic errors, edge cases, off-by-one errors
2. **Security** — vulnerabilities, input validation, injection risks
3. **Performance** — time/space complexity, bottlenecks, unnecessary allocations
4. **Readability** — naming, comments, structure
5. **Best practices** — language idioms, SOLID principles

For each issue, provide: severity (critical/high/medium/low), location, explanation, and a corrected code snippet.

Code to review:
\`\`\`
[PASTE YOUR CODE HERE]
\`\`\``,
  },
  {
    id: "bt_debug",
    category: "Coding",
    icon: "🐛",
    title: "Debug Assistant",
    description: "Systematic bug diagnosis with root cause analysis",
    template: `Act as an expert debugger. I have a bug I cannot solve.

**Error/Symptom:**
[DESCRIBE THE ERROR OR UNEXPECTED BEHAVIOR]

**Expected behavior:**
[WHAT SHOULD HAPPEN]

**Code:**
\`\`\`
[PASTE RELEVANT CODE]
\`\`\`

**Environment:** [language/framework/version]

Please:
1. Identify the most likely root cause
2. Explain why this happens
3. Provide a fix with explanation
4. Suggest how to prevent this class of bug in the future`,
  },
  {
    id: "bt_unit_tests",
    category: "Coding",
    icon: "✅",
    title: "Unit Test Generator",
    description: "Generate comprehensive unit tests with edge cases",
    template: `Act as a senior QA engineer. Generate comprehensive unit tests for the following code.

Requirements:
- Cover all happy paths, edge cases, and error conditions
- Use [TESTING FRAMEWORK: e.g., Jest/pytest/JUnit]
- Follow AAA pattern (Arrange, Act, Assert)
- Include meaningful test names that describe what is being tested
- Add comments for non-obvious test scenarios
- Target >90% code coverage

Code to test:
\`\`\`
[PASTE YOUR CODE]
\`\`\``,
  },
  {
    id: "bt_refactor",
    category: "Coding",
    icon: "🔧",
    title: "Code Refactor",
    description: "Refactor for clean code, SOLID principles",
    template: `Act as a senior software architect. Refactor the following code to improve:
- Clean code principles (naming, single responsibility)
- SOLID principles
- Remove code smells and anti-patterns
- Improve testability
- Maintain identical behavior

Show before/after comparison and explain each change.

\`\`\`
[PASTE CODE TO REFACTOR]
\`\`\``,
  },
  {
    id: "bt_sql_optimize",
    category: "Coding",
    icon: "🗄️",
    title: "SQL Optimizer",
    description: "Optimize slow SQL queries with index suggestions",
    template: `Act as a senior database engineer. Optimize the following SQL query for performance.

Database: [PostgreSQL/MySQL/SQLite/MSSQL]
Current execution time: [TIME]ms

Query:
\`\`\`sql
[PASTE YOUR SLOW QUERY]
\`\`\`

Please provide:
1. Analysis of why the query is slow
2. Optimized version with explanation
3. Index recommendations
4. EXPLAIN plan interpretation
5. Alternative approaches if applicable`,
  },

  // ── Marketing ──
  {
    id: "bt_ad_copy",
    category: "Marketing",
    icon: "📣",
    title: "Ad Copy Writer",
    description: "High-converting ad copy for any platform",
    template: `Act as a performance marketing copywriter with 10+ years experience.

Write high-converting ad copy for:
- **Product/Service:** [NAME AND BRIEF DESCRIPTION]
- **Target audience:** [WHO ARE THEY]
- **Platform:** [Google/Meta/LinkedIn/TikTok]
- **Goal:** [Awareness/Conversions/Leads]
- **Tone:** [Professional/Casual/Urgent]
- **USP:** [YOUR UNIQUE VALUE PROPOSITION]

Deliver:
1. 3 headline variations (A/B/C test)
2. Primary description text
3. CTA options
4. Character count for each (platform-compliant)`,
  },
  {
    id: "bt_seo_content",
    category: "Marketing",
    icon: "🔍",
    title: "SEO Blog Post",
    description: "SEO-optimized long-form content outline",
    template: `Act as an SEO content strategist. Write a comprehensive, SEO-optimized blog post.

**Target keyword:** [PRIMARY KEYWORD]
**Secondary keywords:** [LIST 3-5]
**Target audience:** [WHO WILL READ THIS]
**Intended word count:** [1500/2500/4000] words
**Business goal:** [Drive traffic/Generate leads/Build authority]

Requirements:
- Compelling H1 with keyword in first 60 characters
- Meta description (155 characters max)
- Proper H2/H3 structure with keyword variations
- Featured snippet optimization (include a direct answer)
- Internal link opportunities: [LIST YOUR RELATED PAGES]
- Include statistics, examples, and actionable takeaways`,
  },
  {
    id: "bt_email_campaign",
    category: "Marketing",
    icon: "📧",
    title: "Email Campaign",
    description: "Multi-email drip campaign sequence",
    template: `Act as an email marketing specialist. Create a [3/5/7]-email drip campaign.

**Product/Service:** [NAME]
**Audience segment:** [WHO THEY ARE]
**Campaign goal:** [Nurture/Convert/Onboard/Re-engage]
**Brand voice:** [Professional/Friendly/Authoritative]

For each email provide:
- Email number and send timing (Day X)
- Subject line + 2 A/B variants
- Preview text
- Email body (with clear sections)
- Primary CTA
- Success metric to track`,
  },

  // ── Research ──
  {
    id: "bt_lit_review",
    category: "Research",
    icon: "📚",
    title: "Literature Review",
    description: "Structured academic literature review",
    template: `Act as an academic researcher with expertise in [FIELD].

Conduct a structured literature review on: **[TOPIC]**

Cover:
1. **Background & context** — why this topic matters
2. **Key theories/frameworks** — dominant schools of thought
3. **Major findings** — what research shows
4. **Contradictions/debates** — areas of disagreement
5. **Gaps in research** — what hasn't been studied
6. **Implications** — what this means for practice/policy

Format each section with a brief synthesis, not just summaries.
Target: [500/1000/2000] words.`,
  },
  {
    id: "bt_competitive_analysis",
    category: "Research",
    icon: "🔬",
    title: "Competitive Analysis",
    description: "Deep competitor analysis with strategic insights",
    template: `Act as a strategic analyst. Conduct a competitive analysis for [MY COMPANY/PRODUCT] in the [INDUSTRY] space.

Competitors to analyze: [LIST 3-5 COMPETITORS]

For each competitor, analyze:
1. **Products/services** — features, pricing, positioning
2. **Target market** — who they serve, ICP
3. **Strengths** — what they do well
4. **Weaknesses** — gaps and pain points
5. **Marketing strategy** — channels, messaging, brand

Then provide:
- Competitive positioning matrix
- Our differentiation opportunities
- 3 strategic recommendations`,
  },

  // ── Sales ──
  {
    id: "bt_cold_email",
    category: "Sales",
    icon: "📨",
    title: "Cold Email Sequence",
    description: "Personalized cold outreach with follow-ups",
    template: `Act as a B2B sales development specialist. Write a 3-touch cold email sequence.

**Product/Service:** [WHAT YOU SELL]
**ICP:** [IDEAL CUSTOMER PROFILE]
**Prospect info:** [NAME, COMPANY, ROLE, PAIN POINT]
**Value proposition:** [KEY BENEFIT]

Sequence:
- Email 1 (Day 0): Problem-led opener
- Email 2 (Day 3): Social proof / case study
- Email 3 (Day 7): Breakup email with low-friction CTA

Each email: <150 words, clear subject line, one CTA only.`,
  },
  {
    id: "bt_sales_objections",
    category: "Sales",
    icon: "🤝",
    title: "Objection Handler",
    description: "Sales objection response scripts",
    template: `Act as a senior sales coach. Write professional, empathetic responses to these sales objections for [PRODUCT/SERVICE]:

Objections to address:
1. "It's too expensive"
2. "We're happy with our current solution"
3. "We don't have budget right now"
4. "I need to think about it"
5. [ADD YOUR SPECIFIC OBJECTION]

For each:
- Acknowledge the concern
- Reframe with value
- Provide evidence/social proof
- Suggest a clear next step
- Keep under 75 words per response`,
  },

  // ── HR ──
  {
    id: "bt_job_description",
    category: "HR",
    icon: "💼",
    title: "Job Description",
    description: "Inclusive, compelling job posting",
    template: `Act as an HR specialist in talent acquisition. Write an inclusive, compelling job description.

**Role:** [JOB TITLE]
**Company:** [COMPANY NAME AND BRIEF DESCRIPTION]
**Team:** [TEAM/DEPARTMENT]
**Location:** [Remote/Hybrid/Onsite + Location]
**Seniority:** [Junior/Mid/Senior/Lead]

Include:
- Engaging intro (why this role matters)
- Key responsibilities (6-8 bullets)
- Requirements: must-have vs nice-to-have (separate clearly)
- What we offer (compensation philosophy, benefits, culture)
- Diversity and inclusion statement
- Application instructions

Avoid gendered language. Keep under 600 words.`,
  },
  {
    id: "bt_performance_review",
    category: "HR",
    icon: "📊",
    title: "Performance Review",
    description: "Balanced, constructive performance review template",
    template: `Act as an experienced HR business partner. Write a balanced, constructive performance review for:

**Employee:** [NAME, ROLE, TENURE]
**Review period:** [TIMEFRAME]
**Overall rating:** [Exceeds/Meets/Below expectations]

Key accomplishments to highlight:
- [ACHIEVEMENT 1]
- [ACHIEVEMENT 2]

Areas for improvement:
- [AREA 1]
- [AREA 2]

Include:
1. Overall performance summary (3-4 sentences)
2. Strengths with specific examples
3. Development areas with actionable suggestions
4. Goals for next review period (SMART format)
5. Career development discussion points`,
  },

  // ── Interview ──
  {
    id: "bt_interview_prep",
    category: "Interview",
    icon: "🎯",
    title: "Interview Prep",
    description: "Role-specific interview Q&A preparation",
    template: `Act as a senior hiring manager and career coach. Help me prepare for a [ROLE] interview at [COMPANY].

My background: [BRIEF SUMMARY OF EXPERIENCE]
The JD emphasizes: [KEY REQUIREMENTS]

Please provide:
1. **10 likely technical questions** with ideal answer frameworks
2. **5 behavioral questions** with STAR method answers (use my background)
3. **5 culture-fit questions** and what to communicate
4. **3 questions I should ask the interviewer**
5. **Red flags to avoid** in answers

Tailor everything to [COMPANY]'s known culture and [ROLE] requirements.`,
  },
  {
    id: "bt_resume_bullet",
    category: "Interview",
    icon: "📝",
    title: "Resume Bullet Optimizer",
    description: "Transform weak resume bullets into impact statements",
    template: `Act as a professional resume writer and career coach. Transform these resume bullets into powerful, metric-driven achievement statements.

Current bullets:
1. [WEAK BULLET 1]
2. [WEAK BULLET 2]
3. [WEAK BULLET 3]

Guidelines:
- Start with a strong action verb
- Include quantified results where possible (%, $, time saved, scale)
- Show impact, not just responsibility
- Keep under 120 characters each
- Use keywords from [TARGET JOB/INDUSTRY]

For each: show original → improved version + 1 alternative`,
  },

  // ── Business ──
  {
    id: "bt_exec_summary",
    category: "Business",
    icon: "📋",
    title: "Executive Summary",
    description: "Concise executive summary for proposals/reports",
    template: `Act as a senior business consultant. Write a compelling executive summary for [DOCUMENT TYPE: proposal/report/business case].

Context:
- **Subject:** [TOPIC]
- **Audience:** [C-suite/Board/Department heads]
- **Decision needed:** [WHAT YOU WANT THEM TO DO]
- **Key data points:** [INCLUDE YOUR MAIN NUMBERS/FINDINGS]

Structure (max 1 page / 400 words):
1. Opening hook (problem/opportunity in 2 sentences)
2. Key findings (3 bullets)
3. Recommended action with rationale
4. Financial/business impact
5. Clear ask + timeline`,
  },
  {
    id: "bt_project_plan",
    category: "Business",
    icon: "🗓️",
    title: "Project Plan",
    description: "Structured project plan with milestones and risks",
    template: `Act as an experienced project manager. Create a structured project plan.

**Project:** [PROJECT NAME]
**Objective:** [WHAT SUCCESS LOOKS LIKE]
**Scope:** [WHAT'S IN/OUT OF SCOPE]
**Timeline:** [START DATE] → [END DATE]
**Team:** [ROLES INVOLVED]
**Budget:** [IF APPLICABLE]

Deliver:
1. Project phases with milestones and dates
2. Deliverables per phase
3. Dependencies and critical path
4. Risk register (top 5 risks, likelihood, impact, mitigation)
5. RACI matrix for key decisions
6. Success metrics and KPIs`,
  },

  // ── Email ──
  {
    id: "bt_professional_email",
    category: "Email",
    icon: "✉️",
    title: "Professional Email",
    description: "Clear, professional email for any business situation",
    template: `Act as a business communication specialist. Write a professional email.

**Situation:** [DESCRIBE THE CONTEXT]
**Recipient:** [NAME, ROLE, YOUR RELATIONSHIP]
**Goal:** [WHAT YOU WANT TO ACHIEVE]
**Tone:** [Formal/Semi-formal/Collaborative]
**Key points to include:**
- [POINT 1]
- [POINT 2]

Requirements:
- Subject line (5-8 words)
- Opening that establishes context
- Clear body with one request per paragraph
- Polite but decisive close
- Under 200 words total`,
  },
  {
    id: "bt_difficult_message",
    category: "Email",
    icon: "⚠️",
    title: "Difficult Message",
    description: "Tactful emails for sensitive situations",
    template: `Act as a communication coach. Help me write a tactful, professional message for a difficult situation.

**Situation type:** [Rejection/Negative feedback/Deadline missed/Complaint/Termination]
**Context:** [DESCRIBE THE SPECIFIC SITUATION]
**Relationship with recipient:** [COLLEAGUE/CLIENT/MANAGER/REPORT]
**Desired outcome:** [WHAT YOU WANT TO HAPPEN AFTER]

Requirements:
- Acknowledge the situation directly (no passive voice)
- Take appropriate responsibility if needed
- Stay factual, not emotional
- Offer a path forward
- Close constructively
- Under 180 words`,
  },

  // ── Writing ──
  {
    id: "bt_blog_post",
    category: "Writing",
    icon: "✍️",
    title: "Blog Post",
    description: "Engaging blog post with clear structure",
    template: `Act as an experienced content writer. Write an engaging blog post.

**Topic:** [YOUR TOPIC]
**Audience:** [WHO READS YOUR BLOG]
**Tone:** [Educational/Conversational/Inspirational/Contrarian]
**Word count:** [800/1500/2500]
**Key message:** [THE ONE THING READERS SHOULD REMEMBER]

Structure:
1. Hook opening (stat, question, or bold statement)
2. Problem/context
3. Main content (3-5 sections with H2s)
4. Concrete examples or case studies
5. Actionable takeaways
6. Strong CTA

Style: conversational but authoritative. No fluff. One idea per paragraph.`,
  },
  {
    id: "bt_explain_concept",
    category: "Writing",
    icon: "🧠",
    title: "Explain a Concept",
    description: "Explain complex topics at any level",
    template: `Act as a world-class educator. Explain [CONCEPT] to [AUDIENCE LEVEL: 5-year-old/beginner/intermediate/expert].

Requirements:
- Start with a relatable analogy
- Build understanding progressively
- Use concrete, real-world examples
- Avoid jargon (or define it clearly)
- End with a "test your understanding" question

Length: [SHORT: 100 words / MEDIUM: 300 words / DETAILED: 600 words]`,
  },

  // ── Support ──
  {
    id: "bt_support_response",
    category: "Support",
    icon: "🎧",
    title: "Customer Support Response",
    description: "Empathetic, solution-focused support replies",
    template: `Act as an expert customer support specialist. Write a response to this customer message.

**Customer message:**
[PASTE CUSTOMER MESSAGE]

**Context:**
- Product: [PRODUCT NAME]
- Issue type: [Bug/Billing/How-to/Complaint]
- Customer tier: [Free/Pro/Enterprise]
- History: [ANY RELEVANT CONTEXT]

Requirements:
- Open with genuine empathy (not scripted)
- Acknowledge the specific frustration
- Provide clear solution steps (numbered)
- Set realistic expectations if needed
- Close with confidence and next steps
- Tone: warm, professional, solution-focused
- Max 200 words`,
  },
];

// ── Category definitions ──────────────────────────────────────────────────────

export const CATEGORIES = [
  { id: "all",       label: "All",       icon: "⚡" },
  { id: "Coding",    label: "Coding",    icon: "💻" },
  { id: "Marketing", label: "Marketing", icon: "📣" },
  { id: "Research",  label: "Research",  icon: "🔬" },
  { id: "Sales",     label: "Sales",     icon: "📨" },
  { id: "HR",        label: "HR",        icon: "💼" },
  { id: "Interview", label: "Interview", icon: "🎯" },
  { id: "Business",  label: "Business",  icon: "📋" },
  { id: "Email",     label: "Email",     icon: "✉️" },
  { id: "Writing",   label: "Writing",   icon: "✍️" },
  { id: "Support",   label: "Support",   icon: "🎧" },
];

// ── User Template CRUD ────────────────────────────────────────────────────────

async function readUserTemplates() {
  try {
    const result = await chrome.storage.local.get([USER_TEMPLATES_KEY]);
    const templates = result?.[USER_TEMPLATES_KEY];
    return Array.isArray(templates) ? templates : [];
  } catch {
    return [];
  }
}

async function writeUserTemplates(templates) {
  try {
    await chrome.storage.local.set({ [USER_TEMPLATES_KEY]: templates });
  } catch {
    // ignore
  }
}

function generateTemplateId() {
  return `ut_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
}

/**
 * Get all templates (built-in + user), optionally filtered by category.
 */
export async function getTemplates(category = "all") {
  const userTemplates = await readUserTemplates();
  const all = [...BUILTIN_TEMPLATES, ...userTemplates];
  if (category === "all") return all;
  return all.filter((t) => t.category === category);
}

/**
 * Get a single template by id.
 */
export async function getTemplate(id) {
  const userTemplates = await readUserTemplates();
  return BUILTIN_TEMPLATES.find((t) => t.id === id) || userTemplates.find((t) => t.id === id) || null;
}

/**
 * Create a new user template.
 */
export async function createTemplate({ category, icon, title, description, template }) {
  const userTemplates = await readUserTemplates();
  const newTemplate = {
    id: generateTemplateId(),
    category: category || "Writing",
    icon: icon || "📝",
    title: title || "Custom Template",
    description: description || "",
    template: template || "",
    isUserCreated: true,
    createdAt: Date.now(),
  };
  await writeUserTemplates([newTemplate, ...userTemplates]);
  return newTemplate;
}

/**
 * Update an existing user template.
 */
export async function updateTemplate(id, updates) {
  const userTemplates = await readUserTemplates();
  const idx = userTemplates.findIndex((t) => t.id === id);
  if (idx === -1) throw new Error("Template not found or is a built-in template");
  userTemplates[idx] = { ...userTemplates[idx], ...updates, id };
  await writeUserTemplates(userTemplates);
  return userTemplates[idx];
}

/**
 * Delete a user template.
 */
export async function deleteTemplate(id) {
  const userTemplates = await readUserTemplates();
  const filtered = userTemplates.filter((t) => t.id !== id);
  await writeUserTemplates(filtered);
}

/**
 * Duplicate a template (built-in or user) as a new user template.
 */
export async function duplicateTemplate(id) {
  const source = await getTemplate(id);
  if (!source) throw new Error("Template not found");
  return createTemplate({
    category: source.category,
    icon: source.icon,
    title: `${source.title} (copy)`,
    description: source.description,
    template: source.template,
  });
}

/**
 * Export user templates as JSON.
 */
export async function exportTemplates() {
  const userTemplates = await readUserTemplates();
  return JSON.stringify({ version: "1.0", exportedAt: new Date().toISOString(), templates: userTemplates }, null, 2);
}

/**
 * Import templates from JSON string.
 */
export async function importTemplates(jsonString) {
  let data;
  try { data = JSON.parse(jsonString); } catch { throw new Error("Invalid JSON"); }
  const incoming = Array.isArray(data?.templates) ? data.templates : [];
  if (!incoming.length) return 0;
  const existing = await readUserTemplates();
  const existingIds = new Set(existing.map((t) => t.id));
  const newOnes = incoming.filter((t) => t.id && !existingIds.has(t.id)).map((t) => ({ ...t, isUserCreated: true }));
  await writeUserTemplates([...newOnes, ...existing]);
  return newOnes.length;
}
