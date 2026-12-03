import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  timeout: 90_000,
  use: {
    channel: process.env.ART_WORKBENCH_TEST_BROWSER ?? 'msedge',
    viewport: { width: 1366, height: 820 },
    launchOptions: { chromiumSandbox: true },
    trace: 'retain-on-failure',
  },
});
