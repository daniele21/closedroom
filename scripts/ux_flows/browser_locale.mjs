// Test-only: choose the language before React's i18n provider reads storage.
// Never alter browser/OS preferences or an installed ClosedRoom profile.
export function fixtureLocaleSource(language = 'en') {
  if (!['en', 'it'].includes(language)) throw new Error('Unsupported fixture locale');
  // Limit initialization to the disposable loopback fixture origin.
  return `if (location.hostname === '127.0.0.1') { localStorage.setItem('ui_lang', ${JSON.stringify(language)}); }`;
}

export async function pinWebDriverFixtureLocale(webdriver, port, sessionId, language = 'en') {
  const result = await webdriver(port, 'POST', '/session/' + sessionId + '/goog/cdp/execute', {
    cmd: 'Page.addScriptToEvaluateOnNewDocument',
    params: { source: fixtureLocaleSource(language) },
  });
  if (typeof result?.identifier !== 'string' || !result.identifier) {
    throw new Error('Fixture locale initialization was not registered');
  }
}
