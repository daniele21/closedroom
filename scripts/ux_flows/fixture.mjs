// Expose only the existing synthetic loopback server, without running WebDriver
// or touching evidence directories. The Playwright parent owns its lifetime.
export async function serveFixture(server, port) {
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', resolve);
  });
  await holdFixture(port);
}

export async function holdFixture(port) {
  console.log(`UX_PORT=${port}`);
  process.stdin.resume();
  process.stdin.once('end', () => process.exit(0));
  await new Promise(() => {});
}
