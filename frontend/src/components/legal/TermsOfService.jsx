import React from 'react';

const Section = ({ title, children }) => (
  <section className="mb-10">
    <h2 className="text-xl font-semibold text-slate-900 dark:text-white mb-3 border-b border-slate-200 dark:border-slate-700 pb-2">
      {title}
    </h2>
    <div className="text-slate-600 dark:text-slate-300 space-y-3 leading-relaxed">{children}</div>
  </section>
);

export default function TermsOfService() {
  const EFFECTIVE_DATE = '2025-01-01';

  return (
    <div className="max-w-4xl mx-auto px-6 py-12 font-sans">
      <header className="mb-10">
        <p className="text-sm text-indigo-600 dark:text-indigo-400 font-medium uppercase tracking-wider mb-2">
          Legal · Terms
        </p>
        <h1 className="text-4xl font-bold text-slate-900 dark:text-white">Terms of Service</h1>
        <p className="mt-2 text-slate-500 dark:text-slate-400 text-sm">
          Effective Date: {EFFECTIVE_DATE} · Version 1.0
        </p>
        <p className="mt-4 text-slate-600 dark:text-slate-300">
          These Terms of Service (&ldquo;Terms&rdquo;) govern your access to and use of the Aegis OS platform
          (&ldquo;Service&rdquo;) operated by Aegis OS Inc. (&ldquo;we&rdquo;, &ldquo;us&rdquo;). By accessing the Service, you
          agree to these Terms. If you do not agree, do not use the Service.
        </p>
      </header>

      <Section title="1. Definitions">
        <ul className="list-disc pl-5 space-y-1">
          <li><strong>&ldquo;User&rdquo;</strong> — any individual or entity with an account on the Service.</li>
          <li><strong>&ldquo;Content&rdquo;</strong> — prompts, outputs, configurations, and data submitted by Users.</li>
          <li><strong>&ldquo;Service&rdquo;</strong> — the Aegis OS AI prompt engineering and analysis platform.</li>
        </ul>
      </Section>

      <Section title="2. License &amp; Access">
        <p>
          Subject to these Terms, we grant you a limited, non-exclusive, non-transferable, revocable
          licence to access and use the Service for your internal business or personal purposes.
        </p>
        <p>
          You may not: (a) resell or sublicense access; (b) reverse-engineer or decompile the Service;
          (c) use the Service to train competing AI models without express written consent;
          (d) attempt to extract model weights or system prompts via adversarial queries.
        </p>
      </Section>

      <Section title="3. Acceptable Use">
        <p>You agree <strong>not</strong> to use the Service to:</p>
        <ul className="list-disc pl-5 space-y-1">
          <li>Generate content that is illegal, defamatory, harassing, or violates third-party rights.</li>
          <li>Submit prompts designed to bypass AI safety measures (prompt injection).</li>
          <li>Conduct load tests or automated scraping without our prior written consent.</li>
          <li>Transmit malware, ransomware, or any malicious code.</li>
          <li>Violate any applicable law or regulation, including export control laws.</li>
        </ul>
        <p>
          We reserve the right to suspend or terminate accounts that violate these rules without prior
          notice.
        </p>
      </Section>

      <Section title="4. Intellectual Property">
        <p>
          <strong>Our IP:</strong> The Service, including its software, design, and documentation, is owned by
          Aegis OS Inc. and protected by copyright, trademark, and other laws.
        </p>
        <p>
          <strong>Your Content:</strong> You retain ownership of the prompts and outputs you create. You grant us
          a limited licence to process your Content solely to provide the Service. We do not use your
          Content to train AI models without explicit opt-in consent.
        </p>
      </Section>

      <Section title="5. Fees &amp; Billing">
        <p>
          Free tier usage is subject to monthly quota limits. Paid plans are billed monthly in advance.
          All fees are non-refundable except as required by law. We reserve the right to modify pricing
          with 30 days' notice. Disputed charges must be reported within 60 days of the charge.
        </p>
      </Section>

      <Section title="6. Service Availability &amp; SLA">
        <p>
          We target 99.5% monthly uptime for paid plans. Scheduled maintenance windows will be announced
          72 hours in advance. We are not responsible for downtime caused by third-party infrastructure
          providers, force majeure events, or your own network issues.
        </p>
      </Section>

      <Section title="7. Limitation of Liability">
        <p>
          TO THE MAXIMUM EXTENT PERMITTED BY LAW, OUR TOTAL LIABILITY FOR ANY CLAIM ARISING FROM USE
          OF THE SERVICE SHALL NOT EXCEED THE GREATER OF: (A) THE FEES YOU PAID IN THE PRIOR 12 MONTHS,
          OR (B) USD $100. WE ARE NOT LIABLE FOR INDIRECT, INCIDENTAL, SPECIAL, OR CONSEQUENTIAL
          DAMAGES, INCLUDING LOSS OF PROFITS OR DATA.
        </p>
      </Section>

      <Section title="8. Disclaimer of Warranties">
        <p>
          THE SERVICE IS PROVIDED &ldquo;AS IS&rdquo; AND &ldquo;AS AVAILABLE&rdquo; WITHOUT WARRANTIES OF ANY KIND, EXPRESS
          OR IMPLIED, INCLUDING MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE, OR NON-INFRINGEMENT.
          AI-generated outputs may be inaccurate — always verify before relying on them.
        </p>
      </Section>

      <Section title="9. Indemnification">
        <p>
          You agree to indemnify and hold harmless Aegis OS Inc., its officers, employees, and agents
          from any claims, damages, or expenses (including attorneys' fees) arising from your violation
          of these Terms or applicable law.
        </p>
      </Section>

      <Section title="10. Termination">
        <p>
          Either party may terminate at any time. We may suspend or terminate your account immediately
          for material breach of these Terms. Upon termination, your licence ceases, and we will delete
          your data per our Privacy Policy retention schedule.
        </p>
      </Section>

      <Section title="11. Governing Law &amp; Dispute Resolution">
        <p>
          These Terms are governed by the laws of [Jurisdiction]. Any disputes shall first be submitted
          to good-faith mediation. If unresolved within 30 days, disputes shall be resolved by binding
          arbitration under [Arbitration Rules], except that either party may seek injunctive relief
          in a court of competent jurisdiction.
        </p>
        <p>
          EU/UK consumers retain the right to bring claims before their local courts and to access
          Alternative Dispute Resolution (ADR) schemes as required by applicable law.
        </p>
      </Section>

      <Section title="12. Modifications">
        <p>
          We may modify these Terms and will notify you by email and in-app notice at least 30 days
          before changes take effect. Continued use of the Service after that date constitutes acceptance
          of the updated Terms.
        </p>
      </Section>

      <footer className="mt-12 pt-6 border-t border-slate-200 dark:border-slate-700 text-sm text-slate-400">
        <p>
          Questions? Contact us at{' '}
          <a href="mailto:legal@aegisos.ai" className="text-indigo-500 underline">legal@aegisos.ai</a>
        </p>
        <p className="mt-1">
          <a href="/privacy" className="mr-4 hover:text-indigo-500">Privacy Policy</a>
          <a href="/cookies" className="hover:text-indigo-500">Cookie Policy</a>
        </p>
      </footer>
    </div>
  );
}
