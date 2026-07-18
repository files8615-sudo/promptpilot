/**
 * pipeline/IntentEngine.ts
 * ─────────────────────────
 * Deterministic intent classifier.
 * Cascaded keyword → regex → pattern matching → confidence scoring.
 *
 * Design principles:
 *  - ZERO network calls — runs entirely in the extension process
 *  - ZERO LLM usage for simple classification
 *  - Target: < 5ms per classification
 *  - Full intent manifest: type, language, framework, domain, entities, urgency, output, confidence
 */

export type IntentType =
  | 'BUG_FIX'
  | 'FEATURE'
  | 'REFACTOR'
  | 'DOCUMENTATION'
  | 'TESTING'
  | 'SECURITY'
  | 'PERFORMANCE'
  | 'ARCHITECTURE'
  | 'DEVOPS'
  | 'UNKNOWN';

export type OutputFormat =
  | 'UNIFIED_DIFF'
  | 'CODE_ONLY'
  | 'CODE_WITH_TESTS'
  | 'DOCUMENTATION'
  | 'EXPLANATION'
  | 'JSON'
  | 'REVIEW';

export type Urgency = 'HIGH' | 'MEDIUM' | 'LOW';

export interface IntentManifest {
  type: IntentType;
  language: string | null;
  framework: string | null;
  domain: string | null;
  entities: string[];         // e.g. ["JwtService", "AuthMiddleware"]
  urgency: Urgency;
  outputFormat: OutputFormat;
  constraints: string[];
  confidence: number;          // 0.0 – 1.0
  rawPrompt: string;
}

// ── Rule tables ───────────────────────────────────────────────────────────────

const INTENT_KEYWORDS: Array<{ type: IntentType; keywords: string[]; weight: number }> = [
  { type: 'BUG_FIX',       keywords: ['fix', 'bug', 'broken', 'error', 'crash', 'exception', 'traceback', 'fail', 'not working', 'wrong', 'incorrect', 'issue', 'problem'], weight: 1.0 },
  { type: 'SECURITY',      keywords: ['security', 'vulnerability', 'injection', 'xss', 'csrf', 'auth', 'unauthorized', 'privilege', 'exploit', 'owasp', 'sanitize', 'pentest'], weight: 1.0 },
  { type: 'PERFORMANCE',   keywords: ['slow', 'performance', 'optimize', 'latency', 'memory leak', 'cpu', 'bottleneck', 'profile', 'cache', 'throughput', 'speed up'], weight: 0.95 },
  { type: 'TESTING',       keywords: ['test', 'spec', 'unit test', 'integration test', 'mock', 'coverage', 'assertion', 'jest', 'pytest', 'describe', 'it(', 'expect('], weight: 0.95 },
  { type: 'DOCUMENTATION', keywords: ['document', 'docs', 'readme', 'comment', 'jsdoc', 'docstring', 'explain', 'swagger', 'openapi', 'wiki'], weight: 0.9 },
  { type: 'REFACTOR',      keywords: ['refactor', 'clean up', 'cleanup', 'restructure', 'rename', 'reorganize', 'simplify', 'extract', 'decouple', 'dry'], weight: 0.9 },
  { type: 'FEATURE',       keywords: ['add', 'implement', 'create', 'build', 'new feature', 'support', 'integrate', 'enable', 'allow', 'extend', 'scaffold'], weight: 0.85 },
  { type: 'ARCHITECTURE',  keywords: ['architecture', 'design pattern', 'microservice', 'service mesh', 'api design', 'system design', 'diagram', 'structure', 'schema'], weight: 0.85 },
  { type: 'DEVOPS',        keywords: ['deploy', 'ci/cd', 'docker', 'kubernetes', 'k8s', 'pipeline', 'github actions', 'terraform', 'helm', 'infra', 'container'], weight: 0.85 },
];

const LANGUAGE_PATTERNS: Record<string, RegExp[]> = {
  TypeScript: [/\.(ts|tsx)\b/, /typescript/, /interface\s+\w/, /:\s*\w+\[\]/],
  JavaScript: [/\.(js|jsx|mjs)\b/, /javascript/, /require\(/, /const\s+\w+\s*=/],
  Python:     [/\.py\b/, /python/, /def\s+\w+\(/, /import\s+\w+/, /from\s+\w+\s+import/],
  Go:         [/\.go\b/, /golang/, /func\s+\w+/, /package\s+\w+/],
  Rust:       [/\.rs\b/, /rust/, /fn\s+\w+/, /impl\s+\w+/],
  Java:       [/\.java\b/, /\bclass\s+\w+/, /public\s+static\s+void\s+main/],
  'C#':       [/\.cs\b/, /csharp/, /namespace\s+\w+/, /using\s+System/],
  Ruby:       [/\.rb\b/, /ruby/, /def\s+\w+/, /end$/m],
  PHP:        [/\.php\b/, /\bphp\b/, /<\?php/],
};

const FRAMEWORK_PATTERNS: Record<string, RegExp[]> = {
  'Next.js':     [/next\.js/, /nextjs/, /next\/router/, /getServerSideProps/, /app\/page/],
  React:         [/react/, /jsx/, /useState/, /useEffect/, /ReactDOM/],
  FastAPI:       [/fastapi/, /@app\.(get|post|put|delete)/, /APIRouter/],
  Django:        [/django/, /models\.Model/, /urlpatterns/, /views\.py/],
  Express:       [/express/, /app\.(get|post|put|delete)\(/, /req,\s*res/],
  NestJS:        [/nestjs/, /@Controller/, /@Injectable/, /@Module/],
  'Spring Boot': [/spring\s*boot/, /@RestController/, /@SpringBootApplication/],
  Laravel:       [/laravel/, /Route::/, /Eloquent/],
  Vue:           [/vue/, /\<template\>/, /defineComponent/, /ref\(/],
};

const DOMAIN_PATTERNS: Record<string, RegExp[]> = {
  Authentication: [/auth(?:entication)?/, /jwt/, /oauth/, /login/, /password/, /session/, /token/, /refresh/],
  Payments:       [/payment/, /billing/, /stripe/, /invoice/, /subscription/, /charge/, /transaction/],
  Database:       [/database/, /migration/, /orm/, /query/, /sql/, /postgres/, /mongodb/, /redis/],
  API:            [/\bapi\b/, /endpoint/, /rest/, /graphql/, /webhook/, /route/],
  Email:          [/email/, /smtp/, /sendgrid/, /mailgun/, /inbox/, /template/],
  Storage:        [/storage/, /s3/, /upload/, /file/, /blob/, /bucket/],
  Analytics:      [/analytics/, /metric/, /dashboard/, /telemetry/, /tracking/],
  Security:       [/security/, /encryption/, /tls/, /ssl/, /certificate/, /firewall/],
};

const OUTPUT_PATTERNS: Record<OutputFormat, RegExp[]> = {
  UNIFIED_DIFF:     [/patch/, /diff/, /unified diff/, /change only/],
  CODE_ONLY:        [/code only/, /just the code/, /no explanation/, /return code/],
  CODE_WITH_TESTS:  [/with tests?/, /include tests?/, /and tests?/],
  DOCUMENTATION:    [/document/, /readme/, /docs/],
  EXPLANATION:      [/explain/, /why/, /how does/, /what is/],
  JSON:             [/json/, /as json/, /return json/],
  REVIEW:           [/review/, /audit/, /check/, /analyse/],
};

const URGENCY_PATTERNS: Record<Urgency, RegExp[]> = {
  HIGH:   [/urgent/, /asap/, /immediately/, /critical/, /production/, /hotfix/, /broke/, /outage/],
  MEDIUM: [/soon/, /today/, /important/, /prioritize/],
  LOW:    [/when you can/, /low priority/, /nice to have/, /eventually/],
};

// ── Entity extractor ─────────────────────────────────────────────────────────
// Captures PascalCase identifiers (class/service names) and snake_case filenames
const ENTITY_PATTERNS = [
  /\b([A-Z][a-zA-Z0-9]+(?:Service|Controller|Repository|Handler|Manager|Engine|Provider|Factory|Client|Guard|Middleware|Hook|Component|Module|Router|Store|Util))\b/g,
  /\b([a-z_]+\.(py|ts|js|go|rs|java|cs))\b/g,
  /\b(auth|jwt|oauth|login|user|payment|order|product|session)\b/gi,
];

// ── Classifier ────────────────────────────────────────────────────────────────

export class IntentEngine {
  classify(prompt: string): IntentManifest {
    const lower = prompt.toLowerCase();

    // Stage 1: Intent type (keyword match, highest-weight wins)
    let bestIntent: IntentType = 'UNKNOWN';
    let bestScore = 0;
    for (const rule of INTENT_KEYWORDS) {
      const matches = rule.keywords.filter((kw) => lower.includes(kw)).length;
      if (matches > 0) {
        const score = matches * rule.weight;
        if (score > bestScore) {
          bestScore = score;
          bestIntent = rule.type;
        }
      }
    }

    // Stage 2: Language detection
    let language: string | null = null;
    for (const [lang, patterns] of Object.entries(LANGUAGE_PATTERNS)) {
      if (patterns.some((p) => p.test(prompt))) {
        language = lang;
        break;
      }
    }

    // Stage 3: Framework detection
    let framework: string | null = null;
    for (const [fw, patterns] of Object.entries(FRAMEWORK_PATTERNS)) {
      if (patterns.some((p) => p.test(lower))) {
        framework = fw;
        break;
      }
    }

    // Stage 4: Domain detection
    let domain: string | null = null;
    for (const [d, patterns] of Object.entries(DOMAIN_PATTERNS)) {
      if (patterns.some((p) => p.test(lower))) {
        domain = d;
        break;
      }
    }

    // Stage 5: Entity extraction
    const entities: string[] = [];
    for (const pattern of ENTITY_PATTERNS) {
      const globalPattern = new RegExp(pattern.source, pattern.flags.includes('g') ? pattern.flags : pattern.flags + 'g');
      let match: RegExpExecArray | null;
      while ((match = globalPattern.exec(prompt)) !== null) {
        const entity = match[1] || match[0];
        if (entity && !entities.includes(entity)) {
          entities.push(entity);
        }
      }
    }

    // Stage 6: Urgency
    let urgency: Urgency = 'MEDIUM';
    if (URGENCY_PATTERNS.HIGH.some((p) => p.test(lower))) { urgency = 'HIGH'; }
    else if (URGENCY_PATTERNS.LOW.some((p) => p.test(lower))) { urgency = 'LOW'; }

    // Stage 7: Output format
    let outputFormat: OutputFormat = this._defaultOutputFormat(bestIntent);
    for (const [format, patterns] of Object.entries(OUTPUT_PATTERNS) as Array<[OutputFormat, RegExp[]]>) {
      if (patterns.some((p) => p.test(lower))) {
        outputFormat = format;
        break;
      }
    }

    // Stage 8: Constraints
    const constraints = this._extractConstraints(lower, bestIntent);

    // Stage 9: Confidence
    const confidence = this._computeConfidence(bestScore, language, framework, domain, entities.length, prompt.length);

    return {
      type: bestIntent,
      language,
      framework,
      domain,
      entities,
      urgency,
      outputFormat,
      constraints,
      confidence,
      rawPrompt: prompt,
    };
  }

  private _defaultOutputFormat(type: IntentType): OutputFormat {
    switch (type) {
      case 'BUG_FIX':      return 'UNIFIED_DIFF';
      case 'FEATURE':      return 'CODE_WITH_TESTS';
      case 'REFACTOR':     return 'CODE_ONLY';
      case 'DOCUMENTATION':return 'DOCUMENTATION';
      case 'TESTING':      return 'CODE_WITH_TESTS';
      case 'SECURITY':     return 'REVIEW';
      case 'PERFORMANCE':  return 'CODE_ONLY';
      case 'ARCHITECTURE': return 'EXPLANATION';
      case 'DEVOPS':       return 'CODE_ONLY';
      default:             return 'CODE_ONLY';
    }
  }

  private _extractConstraints(lower: string, type: IntentType): string[] {
    const constraints: string[] = [];
    if (type === 'BUG_FIX') {
      constraints.push('Do not modify existing API contracts');
      constraints.push('Preserve existing test behavior');
      constraints.push('Return minimal patch');
    }
    if (/no breaking changes?/.test(lower)) { constraints.push('No breaking changes'); }
    if (/backward compat/.test(lower))      { constraints.push('Maintain backward compatibility'); }
    if (/no new dep/.test(lower))           { constraints.push('Do not add new dependencies'); }
    if (/type[\- ]safe/.test(lower))        { constraints.push('Maintain type safety'); }
    if (/keep test/.test(lower))            { constraints.push('Preserve all existing tests'); }
    return constraints;
  }

  private _computeConfidence(
    keywordScore: number,
    language: string | null,
    framework: string | null,
    domain: string | null,
    entityCount: number,
    promptLength: number,
  ): number {
    let confidence = Math.min(0.55 + keywordScore * 0.08, 0.85);
    if (language)    { confidence += 0.04; }
    if (framework)   { confidence += 0.04; }
    if (domain)      { confidence += 0.03; }
    if (entityCount > 0) { confidence += Math.min(entityCount * 0.01, 0.04); }
    if (promptLength > 100) { confidence += 0.02; }
    return Math.min(Number(confidence.toFixed(2)), 0.98);
  }
}

/** Singleton */
export const intentEngine = new IntentEngine();
