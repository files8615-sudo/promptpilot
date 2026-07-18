import{r as p,j as e}from"./vendor-CJQY2tGh.js";const g="pp_user_templates",y=[{id:"bt_code_review",category:"Coding",icon:"💻",title:"Code Review",description:"In-depth code review with security and performance focus",template:`Act as a senior software engineer conducting a thorough code review.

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
\`\`\``},{id:"bt_debug",category:"Coding",icon:"🐛",title:"Debug Assistant",description:"Systematic bug diagnosis with root cause analysis",template:`Act as an expert debugger. I have a bug I cannot solve.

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
4. Suggest how to prevent this class of bug in the future`},{id:"bt_unit_tests",category:"Coding",icon:"✅",title:"Unit Test Generator",description:"Generate comprehensive unit tests with edge cases",template:`Act as a senior QA engineer. Generate comprehensive unit tests for the following code.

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
\`\`\``},{id:"bt_refactor",category:"Coding",icon:"🔧",title:"Code Refactor",description:"Refactor for clean code, SOLID principles",template:`Act as a senior software architect. Refactor the following code to improve:
- Clean code principles (naming, single responsibility)
- SOLID principles
- Remove code smells and anti-patterns
- Improve testability
- Maintain identical behavior

Show before/after comparison and explain each change.

\`\`\`
[PASTE CODE TO REFACTOR]
\`\`\``},{id:"bt_sql_optimize",category:"Coding",icon:"🗄️",title:"SQL Optimizer",description:"Optimize slow SQL queries with index suggestions",template:`Act as a senior database engineer. Optimize the following SQL query for performance.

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
5. Alternative approaches if applicable`},{id:"bt_ad_copy",category:"Marketing",icon:"📣",title:"Ad Copy Writer",description:"High-converting ad copy for any platform",template:`Act as a performance marketing copywriter with 10+ years experience.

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
4. Character count for each (platform-compliant)`},{id:"bt_seo_content",category:"Marketing",icon:"🔍",title:"SEO Blog Post",description:"SEO-optimized long-form content outline",template:`Act as an SEO content strategist. Write a comprehensive, SEO-optimized blog post.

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
- Include statistics, examples, and actionable takeaways`},{id:"bt_email_campaign",category:"Marketing",icon:"📧",title:"Email Campaign",description:"Multi-email drip campaign sequence",template:`Act as an email marketing specialist. Create a [3/5/7]-email drip campaign.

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
- Success metric to track`},{id:"bt_lit_review",category:"Research",icon:"📚",title:"Literature Review",description:"Structured academic literature review",template:`Act as an academic researcher with expertise in [FIELD].

Conduct a structured literature review on: **[TOPIC]**

Cover:
1. **Background & context** — why this topic matters
2. **Key theories/frameworks** — dominant schools of thought
3. **Major findings** — what research shows
4. **Contradictions/debates** — areas of disagreement
5. **Gaps in research** — what hasn't been studied
6. **Implications** — what this means for practice/policy

Format each section with a brief synthesis, not just summaries.
Target: [500/1000/2000] words.`},{id:"bt_competitive_analysis",category:"Research",icon:"🔬",title:"Competitive Analysis",description:"Deep competitor analysis with strategic insights",template:`Act as a strategic analyst. Conduct a competitive analysis for [MY COMPANY/PRODUCT] in the [INDUSTRY] space.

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
- 3 strategic recommendations`},{id:"bt_cold_email",category:"Sales",icon:"📨",title:"Cold Email Sequence",description:"Personalized cold outreach with follow-ups",template:`Act as a B2B sales development specialist. Write a 3-touch cold email sequence.

**Product/Service:** [WHAT YOU SELL]
**ICP:** [IDEAL CUSTOMER PROFILE]
**Prospect info:** [NAME, COMPANY, ROLE, PAIN POINT]
**Value proposition:** [KEY BENEFIT]

Sequence:
- Email 1 (Day 0): Problem-led opener
- Email 2 (Day 3): Social proof / case study
- Email 3 (Day 7): Breakup email with low-friction CTA

Each email: <150 words, clear subject line, one CTA only.`},{id:"bt_sales_objections",category:"Sales",icon:"🤝",title:"Objection Handler",description:"Sales objection response scripts",template:`Act as a senior sales coach. Write professional, empathetic responses to these sales objections for [PRODUCT/SERVICE]:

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
- Keep under 75 words per response`},{id:"bt_job_description",category:"HR",icon:"💼",title:"Job Description",description:"Inclusive, compelling job posting",template:`Act as an HR specialist in talent acquisition. Write an inclusive, compelling job description.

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

Avoid gendered language. Keep under 600 words.`},{id:"bt_performance_review",category:"HR",icon:"📊",title:"Performance Review",description:"Balanced, constructive performance review template",template:`Act as an experienced HR business partner. Write a balanced, constructive performance review for:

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
5. Career development discussion points`},{id:"bt_interview_prep",category:"Interview",icon:"🎯",title:"Interview Prep",description:"Role-specific interview Q&A preparation",template:`Act as a senior hiring manager and career coach. Help me prepare for a [ROLE] interview at [COMPANY].

My background: [BRIEF SUMMARY OF EXPERIENCE]
The JD emphasizes: [KEY REQUIREMENTS]

Please provide:
1. **10 likely technical questions** with ideal answer frameworks
2. **5 behavioral questions** with STAR method answers (use my background)
3. **5 culture-fit questions** and what to communicate
4. **3 questions I should ask the interviewer**
5. **Red flags to avoid** in answers

Tailor everything to [COMPANY]'s known culture and [ROLE] requirements.`},{id:"bt_resume_bullet",category:"Interview",icon:"📝",title:"Resume Bullet Optimizer",description:"Transform weak resume bullets into impact statements",template:`Act as a professional resume writer and career coach. Transform these resume bullets into powerful, metric-driven achievement statements.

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

For each: show original → improved version + 1 alternative`},{id:"bt_exec_summary",category:"Business",icon:"📋",title:"Executive Summary",description:"Concise executive summary for proposals/reports",template:`Act as a senior business consultant. Write a compelling executive summary for [DOCUMENT TYPE: proposal/report/business case].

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
5. Clear ask + timeline`},{id:"bt_project_plan",category:"Business",icon:"🗓️",title:"Project Plan",description:"Structured project plan with milestones and risks",template:`Act as an experienced project manager. Create a structured project plan.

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
6. Success metrics and KPIs`},{id:"bt_professional_email",category:"Email",icon:"✉️",title:"Professional Email",description:"Clear, professional email for any business situation",template:`Act as a business communication specialist. Write a professional email.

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
- Under 200 words total`},{id:"bt_difficult_message",category:"Email",icon:"⚠️",title:"Difficult Message",description:"Tactful emails for sensitive situations",template:`Act as a communication coach. Help me write a tactful, professional message for a difficult situation.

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
- Under 180 words`},{id:"bt_blog_post",category:"Writing",icon:"✍️",title:"Blog Post",description:"Engaging blog post with clear structure",template:`Act as an experienced content writer. Write an engaging blog post.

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

Style: conversational but authoritative. No fluff. One idea per paragraph.`},{id:"bt_explain_concept",category:"Writing",icon:"🧠",title:"Explain a Concept",description:"Explain complex topics at any level",template:`Act as a world-class educator. Explain [CONCEPT] to [AUDIENCE LEVEL: 5-year-old/beginner/intermediate/expert].

Requirements:
- Start with a relatable analogy
- Build understanding progressively
- Use concrete, real-world examples
- Avoid jargon (or define it clearly)
- End with a "test your understanding" question

Length: [SHORT: 100 words / MEDIUM: 300 words / DETAILED: 600 words]`},{id:"bt_support_response",category:"Support",icon:"🎧",title:"Customer Support Response",description:"Empathetic, solution-focused support replies",template:`Act as an expert customer support specialist. Write a response to this customer message.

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
- Max 200 words`}],b=[{id:"all",label:"All",icon:"⚡"},{id:"Coding",label:"Coding",icon:"💻"},{id:"Marketing",label:"Marketing",icon:"📣"},{id:"Research",label:"Research",icon:"🔬"},{id:"Sales",label:"Sales",icon:"📨"},{id:"HR",label:"HR",icon:"💼"},{id:"Interview",label:"Interview",icon:"🎯"},{id:"Business",label:"Business",icon:"📋"},{id:"Email",label:"Email",icon:"✉️"},{id:"Writing",label:"Writing",icon:"✍️"},{id:"Support",label:"Support",icon:"🎧"}];async function u(){try{const a=(await chrome.storage.local.get([g]))?.[g];return Array.isArray(a)?a:[]}catch{return[]}}async function w(t){try{await chrome.storage.local.set({[g]:t})}catch{}}function S(){return`ut_${Date.now()}_${Math.random().toString(36).slice(2,7)}`}async function R(t="all"){const a=await u(),i=[...y,...a];return t==="all"?i:i.filter(r=>r.category===t)}async function O(t){const a=await u();return y.find(i=>i.id===t)||a.find(i=>i.id===t)||null}async function f({category:t,icon:a,title:i,description:r,template:l}){const c=await u(),d={id:S(),category:t||"Writing",icon:a||"📝",title:i||"Custom Template",description:r||"",template:l||"",isUserCreated:!0,createdAt:Date.now()};return await w([d,...c]),d}async function N(t){const i=(await u()).filter(r=>r.id!==t);await w(i)}async function x(t){const a=await O(t);if(!a)throw new Error("Template not found");return f({category:a.category,icon:a.icon,title:`${a.title} (copy)`,description:a.description,template:a.template})}function I({tpl:t,onUse:a,onDuplicate:i,onDelete:r}){const[l,c]=p.useState(!1),d=async()=>{try{await navigator.clipboard.writeText(t.template),c(!0),setTimeout(()=>c(!1),1500),a&&a(t)}catch{}};return e.jsxs("div",{className:"pp-tpl-card",role:"article",children:[e.jsxs("div",{className:"pp-tpl-card-header",children:[e.jsx("span",{className:"pp-tpl-icon","aria-hidden":"true",children:t.icon}),e.jsxs("div",{className:"pp-tpl-meta",children:[e.jsx("div",{className:"pp-tpl-title",children:t.title}),e.jsx("div",{className:"pp-tpl-desc",children:t.description})]}),t.isUserCreated&&e.jsx("span",{className:"pp-chip pp-chip--user",children:"Custom"})]}),e.jsxs("div",{className:"pp-tpl-preview",children:[t.template.slice(0,100).replace(/\n/g," "),"…"]}),e.jsxs("div",{className:"pp-tpl-actions",children:[e.jsx("button",{className:"pp-tpl-btn pp-tpl-btn--primary",onClick:d,"aria-label":`Copy ${t.title} template`,children:l?"✓ Copied!":"📋 Use Template"}),e.jsx("button",{className:"pp-tpl-btn",onClick:()=>i(t.id),title:"Duplicate","aria-label":`Duplicate ${t.title}`,children:"⧉"}),t.isUserCreated&&e.jsx("button",{className:"pp-tpl-btn pp-tpl-btn--danger",onClick:()=>r(t.id),title:"Delete","aria-label":`Delete ${t.title}`,children:"🗑"})]})]})}function P({onClose:t,onCreate:a}){const[i,r]=p.useState({icon:"📝",title:"",description:"",category:"Writing",template:""}),[l,c]=p.useState(!1),d=async n=>{if(n.preventDefault(),!(!i.title.trim()||!i.template.trim())){c(!0);try{const o=await f(i);a(o),t()}finally{c(!1)}}};return e.jsx("div",{className:"pp-modal-backdrop",role:"dialog","aria-modal":"true","aria-label":"Create template",children:e.jsxs("div",{className:"pp-modal",children:[e.jsxs("div",{className:"pp-modal-header",children:[e.jsx("span",{children:"Create Template"}),e.jsx("button",{className:"pp-icon-btn",onClick:t,"aria-label":"Close",children:"×"})]}),e.jsxs("form",{className:"pp-modal-body",onSubmit:d,children:[e.jsxs("div",{className:"pp-field-row",children:[e.jsx("input",{className:"pp-input pp-input--sm",value:i.icon,onChange:n=>r(o=>({...o,icon:n.target.value})),maxLength:2,style:{width:40},"aria-label":"Icon"}),e.jsx("input",{className:"pp-input pp-input--sm",placeholder:"Title*",value:i.title,onChange:n=>r(o=>({...o,title:n.target.value})),required:!0,"aria-label":"Title",style:{flex:1}})]}),e.jsx("input",{className:"pp-input",placeholder:"Short description",value:i.description,onChange:n=>r(o=>({...o,description:n.target.value})),"aria-label":"Description"}),e.jsx("select",{className:"pp-input",value:i.category,onChange:n=>r(o=>({...o,category:n.target.value})),"aria-label":"Category",children:b.filter(n=>n.id!=="all").map(n=>e.jsxs("option",{value:n.id,children:[n.icon," ",n.label]},n.id))}),e.jsx("textarea",{className:"pp-input pp-textarea",placeholder:"Template content (use [PLACEHOLDERS] for variables)*",value:i.template,onChange:n=>r(o=>({...o,template:n.target.value})),rows:6,required:!0,"aria-label":"Template content"}),e.jsxs("div",{className:"pp-modal-actions",children:[e.jsx("button",{type:"button",className:"pp-tpl-btn",onClick:t,children:"Cancel"}),e.jsx("button",{type:"submit",className:"pp-tpl-btn pp-tpl-btn--primary",disabled:l,children:l?"Creating…":"Create Template"})]})]})]})})}function L(){const[t,a]=p.useState("all"),[i,r]=p.useState([]),[l,c]=p.useState(""),[d,n]=p.useState(!0),[o,h]=p.useState(!1),m=p.useCallback(async(s=t)=>{n(!0);try{const A=await R(s);r(A)}finally{n(!1)}},[t]);p.useEffect(()=>{m()},[]);const v=s=>{a(s),c(""),m(s)},E=l.trim()?i.filter(s=>s.title.toLowerCase().includes(l.toLowerCase())||s.description.toLowerCase().includes(l.toLowerCase())):i,T=async s=>{await x(s),m()},C=async s=>{window.confirm("Delete this custom template?")&&(await N(s),m())};return e.jsxs("div",{className:"pp-panel",role:"tabpanel","aria-label":"Prompt templates",children:[e.jsxs("div",{className:"pp-panel-toolbar",children:[e.jsxs("div",{className:"pp-search-wrap",style:{flex:1},children:[e.jsx("span",{className:"pp-search-icon","aria-hidden":"true",children:"🔍"}),e.jsx("input",{type:"search",className:"pp-search",placeholder:"Search templates…",value:l,onChange:s=>c(s.target.value),"aria-label":"Search templates",id:"pp-templates-search"})]}),e.jsx("button",{className:"pp-tpl-btn pp-tpl-btn--primary",onClick:()=>h(!0),"aria-label":"Create new template",children:"+ New"})]}),e.jsx("div",{className:"pp-cat-scroll",role:"tablist","aria-label":"Template categories",children:b.map(s=>e.jsxs("button",{role:"tab","aria-selected":t===s.id,className:`pp-cat-pill ${t===s.id?"pp-cat-pill--active":""}`,onClick:()=>v(s.id),children:[s.icon," ",s.label]},s.id))}),d?e.jsx("div",{className:"pp-empty pp-thinking",children:"Loading"}):E.length===0?e.jsxs("div",{className:"pp-empty",children:[e.jsx("div",{className:"pp-empty-icon",children:"📝"}),e.jsx("div",{children:l?"No templates match":"No templates in this category"}),e.jsx("button",{className:"pp-tpl-btn pp-tpl-btn--primary",onClick:()=>h(!0),style:{marginTop:8},children:"Create one"})]}):e.jsx("div",{className:"pp-tpl-grid",children:E.map(s=>e.jsx(I,{tpl:s,onDuplicate:T,onDelete:C},s.id))}),o&&e.jsx(P,{onClose:()=>h(!1),onCreate:()=>m()})]})}export{L as default};
