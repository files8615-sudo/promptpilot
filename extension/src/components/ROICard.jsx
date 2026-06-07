/**
 * ROICard — Aurora Hero Style
 * ============================
 * Displays backend-authoritative ROI metrics with:
 *   - Hero number for cost saved (animated count-up on mount)
 *   - Compression progress bar
 *   - Secondary metrics grid (tokens, retries)
 *
 * RULE: Client NEVER computes money. All values come from roi_metrics.
 */

import { useEffect, useRef, useState } from "react";

// ── Animated Count-Up Hook ──────────────────────────────────────────────────
function useCountUp(target, duration = 900) {
  const [value, setValue] = useState(0);
  const rafRef = useRef(null);

  useEffect(() => {
    const start = performance.now();
    const from = 0;
    const to = Number(target) || 0;

    function step(now) {
      const elapsed = now - start;
      const progress = Math.min(elapsed / duration, 1);
      // Ease-out cubic
      const ease = 1 - Math.pow(1 - progress, 3);
      setValue(from + (to - from) * ease);
      if (progress < 1) {
        rafRef.current = requestAnimationFrame(step);
      }
    }

    rafRef.current = requestAnimationFrame(step);
    return () => { if (rafRef.current) cancelAnimationFrame(rafRef.current); };
  }, [target, duration]);

  return value;
}

// ── Animated Progress Bar ───────────────────────────────────────────────────
function CompressionBar({ pct }) {
  const [width, setWidth] = useState(0);

  useEffect(() => {
    // Trigger CSS transition after mount
    const id = setTimeout(() => setWidth(Math.min(Number(pct) || 0, 100)), 50);
    return () => clearTimeout(id);
  }, [pct]);

  return (
    <div className="roi-progress-row">
      <div className="roi-progress-label">
        <span>Compression</span>
        <strong>{Number(pct).toFixed(1)}%</strong>
      </div>
      <div className="roi-progress-bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <div className="roi-progress-fill" style={{ width: `${width}%` }} />
      </div>
    </div>
  );
}

// ── ROI Card ────────────────────────────────────────────────────────────────
/**
 * @param {{ roi_metrics?: object, source?: string }} props
 */
export default function ROICard({ roi_metrics, source = "web" }) {
  const {
    cost_saved_usd   = 0,
    tokens_saved     = 0,
    compression_pct  = 0,
    retries_avoided  = 0,
    quality_delta    = 0,
  } = roi_metrics ?? {};

  // Animated hero number — must be called unconditionally (Rules of Hooks)
  const animatedCost = useCountUp(cost_saved_usd, 900);
  const costStr = animatedCost.toFixed(4);

  // Guard: only render if there is meaningful data
  if (!roi_metrics) return null;
  if (cost_saved_usd === 0 && tokens_saved === 0 && compression_pct === 0) return null;

  return (
    <section
      className="roi-card animate-in"
      data-testid="roi-card"
      data-source={source}
      aria-label="ROI summary"
    >
      {/* Title */}
      <h3 className="roi-card__title">💰 Savings This Analysis</h3>

      {/* Hero cost number */}
      <div className="roi-card__hero" data-testid="roi-cost-saved">
        <span className="roi-hero-currency">$</span>
        <span className="roi-hero-value">{costStr}</span>
        <span className="roi-hero-label">cost saved</span>
      </div>

      {/* Compression progress bar */}
      {compression_pct > 0 && (
        <CompressionBar pct={compression_pct} />
      )}

      {/* Secondary metrics */}
      <div className="roi-card__metrics" data-testid="roi-metrics-grid">
        <div className="roi-metric" data-testid="roi-tokens-saved">
          <span className="roi-metric__icon">📉</span>
          <span className="roi-metric__value">{Number(tokens_saved).toLocaleString()}</span>
          <span className="roi-metric__label">Tokens Saved</span>
        </div>

        <div className="roi-metric" data-testid="roi-compression-pct">
          <span className="roi-metric__icon">⚡</span>
          <span className="roi-metric__value">{Number(compression_pct).toFixed(1)}%</span>
          <span className="roi-metric__label">Compressed</span>
        </div>

        {retries_avoided > 0 ? (
          <div className="roi-metric" data-testid="roi-retries-avoided">
            <span className="roi-metric__icon">🔁</span>
            <span className="roi-metric__value">{retries_avoided}</span>
            <span className="roi-metric__label">Retries Avoided</span>
          </div>
        ) : (
          <div className="roi-metric">
            <span className="roi-metric__icon">✅</span>
            <span className="roi-metric__value">0</span>
            <span className="roi-metric__label">Retries</span>
          </div>
        )}
      </div>

      {quality_delta > 0 && (
        <p className="roi-card__quality" data-testid="roi-quality-delta">
          ✅ Quality improved by +{quality_delta} points
        </p>
      )}

      <p className="roi-card__attribution" data-testid="roi-attribution">
        Computed server-side — verified accurate
      </p>
    </section>
  );
}
