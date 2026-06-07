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

const Badge = ({ type }) => {
  const styles = {
    necessary: 'bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-200',
    functional: 'bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-200',
    analytics: 'bg-amber-100 text-amber-800 dark:bg-amber-900 dark:text-amber-200',
  };
  return (
    <span className={`inline-block px-2 py-0.5 rounded-full text-xs font-medium ${styles[type] || styles.necessary}`}>
      {type}
    </span>
  );
};

export default function CookiePolicy() {
  return (
    <div className="max-w-4xl mx-auto px-6 py-12 font-sans">
      <header className="mb-10">
        <p className="text-sm text-indigo-600 dark:text-indigo-400 font-medium uppercase tracking-wider mb-2">
          Legal · Cookies
        </p>
        <h1 className="text-4xl font-bold text-slate-900 dark:text-white">Cookie Policy</h1>
        <p className="mt-2 text-slate-500 dark:text-slate-400 text-sm">
          Effective Date: 2025-01-01 · Version 1.0
        </p>
        <p className="mt-4 text-slate-600 dark:text-slate-300">
          This Cookie Policy explains what cookies and similar tracking technologies Aegis OS uses,
          why we use them, and how you can manage your preferences.
        </p>
      </header>

      <Section title="1. What Are Cookies?">
        <p>
          Cookies are small text files stored on your device by your browser when you visit a website.
          They help websites remember your preferences, keep you logged in, and collect diagnostic
          information. Similar technologies include localStorage, sessionStorage, and pixel tags.
        </p>
      </Section>

      <Section title="2. Cookie Register">
        <p>Below is a complete register of cookies we set or may set:</p>
        <Table
          headers={['Cookie Name', 'Type', 'Purpose', 'Duration', 'Provider']}
          rows={[
            ['sb-access-token', 'necessary', 'Supabase authentication JWT — keeps you logged in', 'Session', 'Supabase'],
            ['sb-refresh-token', 'necessary', 'Silent token refresh to maintain sessions', '30 days', 'Supabase'],
            ['aegis_cookie_consent', 'necessary', 'Records your cookie consent choice', '12 months', 'Aegis OS'],
            ['aegis_theme', 'functional', 'Stores your light/dark mode preference', '12 months', 'Aegis OS'],
            ['_ga', 'analytics', 'Google Analytics — aggregate page-view statistics', '2 years', 'Google (if enabled)'],
            ['_ga_*', 'analytics', 'Google Analytics session ID', '2 years', 'Google (if enabled)'],
          ]}
        />
        <p className="text-sm text-slate-500 dark:text-slate-400 mt-2">
          <Badge type="necessary" /> cookies are set automatically and cannot be disabled.{' '}
          <Badge type="functional" /> and <Badge type="analytics" /> cookies are only set after
          you click &ldquo;Accept All&rdquo; in the cookie banner.
        </p>
      </Section>

      <Section title="3. Strictly Necessary Cookies">
        <p>
          These cookies are essential for the website to function and cannot be disabled without
          breaking authentication or session security. No consent is required for strictly necessary
          cookies under GDPR Recital 47 and ePrivacy Directive Article 5(3).
        </p>
      </Section>

      <Section title="4. Functional Cookies">
        <p>
          Functional cookies remember your preferences (e.g., theme, language). These are set only
          if you accept functional cookies in the cookie banner. You can change this at any time in
          <a href="/settings/privacy" className="text-indigo-600 dark:text-indigo-400 underline ml-1">
            Privacy Settings
          </a>.
        </p>
      </Section>

      <Section title="5. Analytics Cookies">
        <p>
          If you accept analytics cookies, we use Google Analytics to understand how users interact
          with the platform in aggregate. All data is anonymised (IP masking enabled) and cannot be
          used to identify you. You can opt out at any time.
        </p>
      </Section>

      <Section title="6. Third-Party Cookies">
        <p>
          We do not permit third-party advertising or tracking cookies. Any third-party services
          (listed in Section 5 of our <a href="/privacy" className="text-indigo-600 dark:text-indigo-400 underline">Privacy Policy</a>)
          that set cookies do so under their own privacy policies.
        </p>
      </Section>

      <Section title="7. Managing Your Cookie Preferences">
        <ul className="list-disc pl-5 space-y-2">
          <li>
            <strong>In-app:</strong> Visit{' '}
            <a href="/settings/privacy" className="text-indigo-600 dark:text-indigo-400 underline">
              Settings → Privacy
            </a>{' '}
            to adjust your cookie preferences at any time.
          </li>
          <li>
            <strong>Browser settings:</strong> You can block or delete cookies via your browser's
            privacy settings. Note that blocking necessary cookies will prevent login.
          </li>
          <li>
            <strong>Google Analytics opt-out:</strong> Install the{' '}
            <a href="https://tools.google.com/dlpage/gaoptout" target="_blank" rel="noreferrer"
              className="text-indigo-600 dark:text-indigo-400 underline">
              Google Analytics opt-out browser add-on
            </a>.
          </li>
        </ul>
      </Section>

      <footer className="mt-12 pt-6 border-t border-slate-200 dark:border-slate-700 text-sm text-slate-400">
        <p>Questions? Contact us at <a href="mailto:dpo@aegisos.ai" className="text-indigo-500 underline">dpo@aegisos.ai</a></p>
        <p className="mt-1">
          <a href="/privacy" className="mr-4 hover:text-indigo-500">Privacy Policy</a>
          <a href="/terms" className="hover:text-indigo-500">Terms of Service</a>
        </p>
      </footer>
    </div>
  );
}
