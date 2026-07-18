/**
 * pipeline/ConfidenceEngine.ts
 * ─────────────────────────────
 * Context Confidence & Coverage Scoring Engine
 *
 * Computes coverage matrices and statistical confidence that the compiled
 * context includes all files needed to solve the query.
 * Checks for: Tests included, APIs included, Database schemas included.
 */
import type { ContextPlan } from './ContextEngine';
import type { IntentManifest } from './IntentEngine';

export interface CoverageDetail {
  category: 'Tests' | 'API' | 'Database' | 'Authentication' | 'Business Logic';
  status: 'Included' | 'Excluded' | 'Partial';
  percentage: number;
}

export interface ConfidenceScore {
  confidencePercent: number;
  coverageDetails: CoverageDetail[];
}

export class ConfidenceEngine {
  calculate(intent: IntentManifest, plan: ContextPlan): ConfidenceScore {
    const coverageDetails: CoverageDetail[] = [];
    let confidence = 50; // base score

    const filePaths = plan.files.map(f => f.node.path.toLowerCase());

    // 1. Check Tests inclusion
    const hasTests = filePaths.some(p => p.includes('test') || p.includes('spec'));
    const needsTests = intent.type === 'TESTING' || intent.type === 'BUG_FIX' || intent.type === 'FEATURE';
    coverageDetails.push({
      category: 'Tests',
      status: hasTests ? 'Included' : needsTests ? 'Excluded' : 'Included', // Tests included or not needed
      percentage: hasTests ? 100 : needsTests ? 0 : 100,
    });

    // 2. Check API Endpoint inclusion
    const hasApi = filePaths.some(p => p.includes('route') || p.includes('api') || p.includes('controller'));
    const needsApi = intent.domain === 'API' || intent.framework !== null;
    coverageDetails.push({
      category: 'API',
      status: hasApi ? 'Included' : needsApi ? 'Partial' : 'Included',
      percentage: hasApi ? 100 : needsApi ? 50 : 100,
    });

    // 3. Check Database schemas inclusion
    const hasDb = filePaths.some(p => p.includes('db') || p.includes('model') || p.includes('schema') || p.includes('sql'));
    const needsDb = intent.domain === 'Database' || intent.type === 'FEATURE';
    coverageDetails.push({
      category: 'Database',
      status: hasDb ? 'Included' : needsDb ? 'Partial' : 'Included',
      percentage: hasDb ? 100 : needsDb ? 40 : 100,
    });

    // 4. Domain specific check (e.g. Authentication domain)
    if (intent.domain === 'Authentication') {
      const hasAuth = filePaths.some(p => p.includes('auth') || p.includes('jwt') || p.includes('session'));
      coverageDetails.push({
        category: 'Authentication',
        status: hasAuth ? 'Included' : 'Excluded',
        percentage: hasAuth ? 92 : 10,
      });
    } else {
      // General business logic check
      const hasLogic = filePaths.some(p => !p.includes('test') && !p.includes('spec') && !p.includes('md'));
      coverageDetails.push({
        category: 'Business Logic',
        status: hasLogic ? 'Included' : 'Excluded',
        percentage: hasLogic ? 95 : 0,
      });
    }

    // Calculate final aggregate confidence
    const totalPercentage = coverageDetails.reduce((sum, item) => sum + item.percentage, 0);
    const avgCoverage = totalPercentage / coverageDetails.length;
    confidence = Math.min(100, Math.max(50, Math.round(avgCoverage * 0.9 + (intent.confidence * 10))));

    return {
      confidencePercent: confidence,
      coverageDetails,
    };
  }
}

/** Singleton */
export const confidenceEngine = new ConfidenceEngine();
