/**
 * Expert prompt templates for the Library view.
 * Extracted from App.jsx to keep the main component clean.
 */
export const EXPERT_PROMPTS = [
  {
    id: 'marketing-email',
    title: 'Marketing Email Brief',
    profession: 'Marketing Expert',
    prompt:
      'Write a persuasive marketing email for a new product launch targeting small business owners. Highlight the key benefits, include a strong call to action, and keep the tone professional yet approachable.'
  },
  {
    id: 'product-launch',
    title: 'Product Launch Plan',
    profession: 'Product Strategy Expert',
    prompt:
      'Create a step-by-step product launch plan for a SaaS product targeted at remote teams. Include messaging pillars, launch timeline, and success metrics.'
  },
  {
    id: 'support-response',
    title: 'Customer Support Response',
    profession: 'Customer Experience Expert',
    prompt:
      'Draft a friendly and professional customer support response that resolves a billing issue and retains the customer. Keep the language clear and empathetic.'
  },
  {
    id: 'executive-summary',
    title: 'Executive Summary',
    profession: 'Business Consultant',
    prompt:
      'Generate an executive summary for a quarterly business review that highlights growth, challenges, and next-step strategic priorities.'
  },
  {
    id: 'sales-cold-outreach',
    title: 'Cold Outreach Message',
    profession: 'Sales Specialist',
    prompt:
      'Write a personalized cold outreach message for a B2B decision-maker in the logistics sector. Keep it concise, credibility-focused, and end with a low-friction CTA.'
  },
  {
    id: 'linkedin-post',
    title: 'LinkedIn Thought Leadership Post',
    profession: 'Brand Strategist',
    prompt:
      'Draft a LinkedIn thought leadership post about AI adoption in mid-sized companies. Include a strong hook, one practical insight, and a question to boost engagement.'
  },
  {
    id: 'youtube-script',
    title: 'YouTube Video Script',
    profession: 'Content Creator',
    prompt:
      'Create a 5-minute YouTube script for beginners on prompt engineering. Include intro hook, 3 actionable tips, and a clear outro CTA.'
  },
  {
    id: 'seo-blog-outline',
    title: 'SEO Blog Outline',
    profession: 'SEO Specialist',
    prompt:
      'Build an SEO blog outline for the keyword "best AI tools for startups" including H1, H2 sections, FAQs, and internal linking suggestions.'
  },
  {
    id: 'ad-copy-variants',
    title: 'Ad Copy Variants',
    profession: 'Performance Marketer',
    prompt:
      'Generate 5 high-converting ad copy variants for a productivity app targeting remote workers. Emphasize pain points, outcomes, and urgency.'
  },
  {
    id: 'landing-page-copy',
    title: 'Landing Page Copy',
    profession: 'Conversion Copywriter',
    prompt:
      'Write conversion-focused landing page copy for a SaaS invoicing product, including hero headline, trust section, key benefits, and CTA text.'
  },
  {
    id: 'job-description',
    title: 'Job Description',
    profession: 'HR Recruiter',
    prompt:
      'Create a clear and inclusive job description for a Senior Frontend Engineer role. Include responsibilities, required skills, and preferred experience.'
  },
  {
    id: 'interview-question-bank',
    title: 'Interview Questions Bank',
    profession: 'Hiring Manager',
    prompt:
      'Prepare a structured interview question bank for hiring a Product Manager, grouped by product thinking, execution, stakeholder management, and leadership.'
  },
  {
    id: 'meeting-notes-summary',
    title: 'Meeting Notes Summary',
    profession: 'Operations Lead',
    prompt:
      'Summarize raw meeting notes into decisions made, open questions, owners, and deadlines in a clean format suitable for team follow-up.'
  },
  {
    id: 'project-plan',
    title: 'Project Plan Draft',
    profession: 'Project Manager',
    prompt:
      'Draft a project plan for launching a mobile app in 8 weeks, including milestones, dependencies, team responsibilities, and risk mitigation.'
  },
  {
    id: 'bug-report-template',
    title: 'Bug Report Template',
    profession: 'QA Engineer',
    prompt:
      'Create a detailed bug report template with reproduction steps, expected vs actual behavior, environment details, severity, and logs.'
  },
  {
    id: 'api-docs-template',
    title: 'API Documentation Template',
    profession: 'Technical Writer',
    prompt:
      'Generate an API documentation template for a REST endpoint, including request schema, sample responses, error codes, and usage examples.'
  },
  {
    id: 'pricing-page-copy',
    title: 'Pricing Page Copy',
    profession: 'Growth Marketer',
    prompt:
      'Write pricing page copy for Free and Pro plans with a clear value ladder, benefit bullets, and a persuasive upgrade CTA.'
  },
  {
    id: 'customer-onboarding-email',
    title: 'Customer Onboarding Email',
    profession: 'Customer Success Manager',
    prompt:
      'Draft a customer onboarding welcome email sequence (Day 0, Day 3, Day 7) focused on activation and quick wins for new users.'
  },
  {
    id: 'case-study-template',
    title: 'Case Study Template',
    profession: 'Content Marketing Manager',
    prompt:
      'Create a case study template highlighting client challenge, implemented solution, measurable outcomes, and testimonial pull quote.'
  },
  {
    id: 'press-release',
    title: 'Product Press Release',
    profession: 'PR Specialist',
    prompt:
      'Write a product launch press release announcing a new AI-powered workflow assistant. Include headline, quote, key features, and media contact.'
  },
  {
    id: 'proposal-draft',
    title: 'Client Proposal Draft',
    profession: 'Agency Consultant',
    prompt:
      'Draft a client proposal for a 3-month digital strategy engagement with scope, deliverables, timeline, pricing structure, and assumptions.'
  },
  {
    id: 'social-content-calendar',
    title: 'Social Content Calendar',
    profession: 'Social Media Manager',
    prompt:
      'Create a 2-week social media content calendar for a fintech startup across LinkedIn and X, with post themes, hooks, and CTA ideas.'
  },
  {
    id: 'feature-announcement',
    title: 'Feature Announcement',
    profession: 'Product Marketing Manager',
    prompt:
      'Write a feature announcement for existing users introducing a new analytics dashboard. Include benefit-driven messaging and adoption tips.'
  },
  {
    id: 'refund-response',
    title: 'Refund Request Response',
    profession: 'Support Lead',
    prompt:
      'Draft a professional response to a refund request that is empathetic, policy-compliant, and offers retention alternatives where appropriate.'
  }
];

/**
 * Page title map used by the layout header.
 */
export const PAGE_TITLES = {
  home: 'AI Co-Pilot',
  results: 'Analysis Results',
  analytics: 'Analytics Dashboard',
  history: 'History',
  library: 'Expert Prompts Library',
  console: 'Agent Console',
  clarifying: 'Clarifying Questions',
  scorecard: 'Scorecard',
  pricing: 'Pricing Plans',
  ab_test: 'A/B Labs',
  chat: 'Chat',
};

/**
 * Route path ↔ view key mapping.
 * This maps URL paths to the internal view keys used throughout the app.
 */
export const ROUTE_MAP = {
  '/': 'home',
  '/chat': 'chat',
  '/results': 'results',
  '/analytics': 'analytics',
  '/history': 'history',
  '/library': 'library',
  '/console': 'console',
  '/clarifying': 'clarifying',
  '/scorecard': 'scorecard',
  '/pricing': 'pricing',
  '/ab-test': 'ab_test',
};

/** Reverse lookup: view key → route path */
export const VIEW_TO_ROUTE = Object.fromEntries(
  Object.entries(ROUTE_MAP).map(([path, key]) => [key, path])
);

/** Free-tier guest limits — matches FREE plan quota in services/plan_config.py */
export const FREE_PROMPT_LIMIT = 5;
export const SOFT_NUDGE_AT     = 3;

/** Plan upgrade nudge messages */
export const PLAN_UPGRADE_NUDGE = {
  free:     'You\'re on the Free plan (50 msgs/mo, BYOK). Upgrade to Starter for ₹99/mo — no API key needed.',
  starter:  'You\'re on Starter (500 msgs/mo). Upgrade to Pro for ₹599/mo and unlock Claude Haiku 3.5 multi-model routing.',
  pro:      'You\'re on Pro (1,500 msgs/mo). Upgrade to Team for ₹1,999/mo and unlock shared workspace + 6,000 msgs.',
  team:     'You\'re on Team (6,000 msgs/mo). Upgrade to Business for ₹4,999/mo and unlock 15,000 msgs + 15 seats.',
  business: 'You\'re on Business (15,000 msgs/mo). Upgrade to Enterprise for ₹9,999/mo and unlock Claude Sonnet 4, SSO & unlimited seats.',
};
