import React from 'react';

const Section = ({ title, children }) => (
  <section className="mb-10">
    <h2 className="text-xl font-semibold text-slate-900 dark:text-white mb-3 border-b border-slate-200 dark:border-slate-700 pb-2">
      {title}
    </h2>
    <div className="text-slate-600 dark:text-slate-300 space-y-3 leading-relaxed">{children}</div>
  </section>
);

const Table = ({ headers, rows }) => (
  <div className="overflow-x-auto my-4">
    <table className="w-full text-sm border-collapse">
      <thead>
        <tr className="bg-slate-100 dark:bg-slate-800">
          {headers.map((h) => (
            <th key={h} className="text-left px-4 py-2 font-semibold text-slate-700 dark:text-slate-200 border border-slate-200 dark:border-slate-700">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={i} className="odd:bg-white even:bg-slate-50 dark:odd:bg-slate-900 dark:even:bg-slate-800">
            {row.map((cell, j) => (
              <td key={j} className="px-4 py-2 border border-slate-200 dark:border-slate-700 text-slate-600 dark:text-slate-300">
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

export default function PrivacyPolicy() {
  const EFFECTIVE_DATE = '2025-01-01';
  const DPO_EMAIL = 'dpo@aegisos.ai';

  return (
    <div className="max-w-4xl mx-auto px-6 py-12 font-sans">
      <header className="mb-10">
        <p className="text-sm text-indigo-600 dark:text-indigo-400 font-medium uppercase tracking-wider mb-2">
          Legal · Privacy
        </p>
        <h1 className="text-4xl font-bold text-slate-900 dark:text-white">Privacy Policy</h1>
        <p className="mt-2 text-slate-500 dark:text-slate-400 text-sm">
          Effective Date: {EFFECTIVE_DATE} · Version 1.0
        </p>
        <p className="mt-4 text-slate-600 dark:text-slate-300">
          Aegis OS (&ldquo;we&rdquo;, &ldquo;us&rdquo;, &ldquo;our&rdquo;) is committed to protecting your personal data. This
          Privacy Policy explains how we collect, use, share, and safeguard information in accordance with
          the EU General Data Protection Regulation (GDPR), UK GDPR, California Consumer Privacy Act (CCPA),
          and all applicable data-protection laws.
        </p>
      </header>

      <Section title="1. Controller &amp; Contact Details">
        <p>
          <strong>Data Controller:</strong> Aegis OS Inc., [Company Address]
        </p>
        <p>
          <strong>Data Protection Officer (DPO):</strong>{' '}
          <a href={`mailto:${DPO_EMAIL}`} className="text-indigo-600 dark:text-indigo-400 underline">
            {DPO_EMAIL}
          </a>
        </p>
        <p>
          For DSAR requests, deletion, or portability exercises, email the DPO with the subject line
          "DSAR Request – [Your Account Email]".
        </p>
      </Section>

      <Section title="2. Data We Collect">
        <Table
          headers={['Category', 'Examples', 'Source', 'Purpose']}
          rows={[
            ['Account Data', 'Name, email, hashed password', 'Provided by you at registration', 'Authentication, service delivery'],
            ['Usage Data', 'Prompts submitted, analysis results, session timestamps', 'Automatically collected', 'Platform functionality, quality improvement'],
            ['Billing Data', 'Plan type, quota usage (no card data stored)', 'Subscription events', 'Billing, quota enforcement'],
            ['Technical Data', 'IP address, browser user-agent, request trace IDs', 'Automatically collected', 'Security, debugging, observability'],
            ['Preference Data', 'Cache opt-in setting, theme preference', 'Provided by you', 'Personalisation'],
          ]}
        />
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-2">
          We do <strong>not</strong> collect special-category data (health, biometric, ethnicity, political
          opinions) and do not sell your personal data.
        </p>
      </Section>

      <Section title="3. Lawful Basis for Processing (GDPR Article 6)">
        <Table
          headers={['Processing Activity', 'Lawful Basis', 'Article Reference']}
          rows={[
            ['Account creation &amp; authentication', 'Contract performance', 'Art. 6(1)(b)'],
            ['Prompt analysis &amp; AI features', 'Contract performance', 'Art. 6(1)(b)'],
            ['Prompt caching (semantic reuse)', 'Consent (opt-in toggle)', 'Art. 6(1)(a)'],
            ['Security logging &amp; fraud detection', 'Legitimate interests', 'Art. 6(1)(f)'],
            ['Analytics &amp; service improvement', 'Legitimate interests', 'Art. 6(1)(f)'],
            ['Legal obligation compliance', 'Legal obligation', 'Art. 6(1)(c)'],
          ]}
        />
      </Section>

      <Section title="4. Retention Schedule">
        <Table
          headers={['Data Type', 'Retention Period', 'Deletion Mechanism']}
          rows={[
            ['Prompt analyses (authenticated)', '12 months from creation', 'Automated TTL via gdpr_retention engine'],
            ['Prompt analyses (guest/anonymous)', '30 days', 'Automated TTL'],
            ['Audit logs', '7 years (legal obligation)', 'Scheduled deletion after 7y'],
            ['Usage / billing records', '7 years', 'Scheduled deletion after 7y'],
            ['Account data', 'Until deletion requested', 'Self-service via Privacy Settings or DSAR'],
            ['Security/access logs', '90 days rolling', 'Automated log rotation'],
          ]}
        />
      </Section>

      <Section title="5. Subprocessors">
        <Table
          headers={['Subprocessor', 'Purpose', 'Data Transferred', 'Region']}
          rows={[
            ['Supabase', 'Database &amp; authentication', 'Account data, usage data', 'EU (Frankfurt)'],
            ['Upstash / Redis', 'Prompt cache', 'Anonymised prompt hashes', 'EU'],
            ['OpenAI / Anthropic / Google', 'LLM inference (prompts forwarded)', 'Prompt text', 'US (SCCs apply)'],
            ['Sentry', 'Error monitoring', 'Stack traces, trace IDs (PII scrubbed)', 'US (SCCs apply)'],
            ['Datadog', 'Observability metrics', 'Aggregate metrics, no PII', 'US/EU'],
          ]}
        />
        <p className="text-sm text-slate-500 dark:text-slate-400">
          All US-based subprocessors are bound by Standard Contractual Clauses (SCCs, EC Decision
          2021/914) and, where applicable, the EU-U.S. Data Privacy Framework (DPF).
        </p>
      </Section>

      <Section title="6. International Transfers">
        <p>
          When personal data is transferred outside the European Economic Area (EEA) or UK, we rely on:
        </p>
        <ul className="list-disc pl-5 space-y-1">
          <li>
            <strong>Standard Contractual Clauses (SCCs)</strong> — EU Commission Decision 2021/914 (Module 2
            Controller-to-Processor) for transfers to US-based providers.
          </li>
          <li>
            <strong>EU-U.S. Data Privacy Framework (DPF)</strong> — where the receiving entity is DPF-certified.
          </li>
          <li>
            <strong>UK IDTA</strong> — for UK-originating transfers where required.
          </li>
        </ul>
      </Section>

      <Section title="7. Your Rights (GDPR Articles 15–22 / CCPA)">
        <ul className="list-disc pl-5 space-y-2">
          <li><strong>Access (Art. 15 / CCPA §1798.100):</strong> Request a copy of all data we hold — use <em>Settings → Privacy → Download Data</em>.</li>
          <li><strong>Rectification (Art. 16):</strong> Correct inaccurate personal data by updating your account profile.</li>
          <li><strong>Erasure (Art. 17 / CCPA §1798.105):</strong> Delete your account and all associated data — use <em>Settings → Privacy → Delete Account</em>.</li>
          <li><strong>Portability (Art. 20):</strong> Export your data in JSON format via <em>Settings → Privacy → Download Data</em>.</li>
          <li><strong>Withdraw Consent (Art. 7):</strong> Disable prompt caching at any time in <em>Settings → Privacy</em>.</li>
          <li><strong>Objection (Art. 21):</strong> Object to processing based on legitimate interests — contact the DPO.</li>
          <li><strong>Lodge a Complaint:</strong> You may complain to your local supervisory authority (e.g., the ICO in the UK, or your national DPA in the EU).</li>
        </ul>
        <p className="mt-3">
          We will respond to all DSAR requests within 30 days (extendable to 90 days for complex requests).
        </p>
      </Section>

      <Section title="8. Cookies">
        <p>
          We use strictly necessary cookies for session management and authentication only. Optional
          analytical cookies are not set until you explicitly accept them. See our{' '}
          <a href="/cookies" className="text-indigo-600 dark:text-indigo-400 underline">Cookie Policy</a> for
          the full cookie register.
        </p>
      </Section>

      <Section title="9. Security">
        <p>
          We implement: Column-Level Encryption (CLE) for external API keys, Row-Level Security (RLS) tenant
          isolation, HMAC-SHA256 chained audit logs, automated PII scrubbing in application logs, TLS 1.3
          in transit, and AES-256 at rest. We conduct annual penetration tests.
        </p>
      </Section>

      <Section title="10. Updates to This Policy">
        <p>
          We may update this policy and will notify you by email and in-app banner at least 30 days
          before material changes take effect. Continued use after that date constitutes acceptance.
        </p>
      </Section>

      <footer className="mt-12 pt-6 border-t border-slate-200 dark:border-slate-700 text-sm text-slate-400">
        <p>
          Questions? Contact our DPO at{' '}
          <a href={`mailto:${DPO_EMAIL}`} className="text-indigo-500 underline">{DPO_EMAIL}</a>
        </p>
        <p className="mt-1">
          <a href="/terms" className="mr-4 hover:text-indigo-500">Terms of Service</a>
          <a href="/cookies" className="hover:text-indigo-500">Cookie Policy</a>
        </p>
      </footer>
    </div>
  );
}
