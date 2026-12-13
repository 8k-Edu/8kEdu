const routes = require('./routes.json')
const base = process.env.QUALITY_BASE_URL || 'http://127.0.0.1:5180'

module.exports = {
  ci: {
    collect: {
      url: routes.map((route) => base + route.path),
      numberOfRuns: Number(process.env.QUALITY_LH_RUNS || 1),
      settings: {
        chromeFlags: '--headless=new --no-sandbox --disable-dev-shm-usage',
        // The hermetic stack has no catalog DB, so the study guide's /api/catalog/video 500s.
        // Console errors already gate deploys via scripts/browser-smoke.mjs; auditing them here
        // would measure the runner's missing backend instead of the build.
        skipAudits: ['errors-in-console'],
        // The YouTube embed is third-party and its load time swings LCP between 0.8 s and 12 s
        // run to run. Block it so the budget measures our bundle and layout, not Google's CDN.
        blockedUrlPatterns: [
          '*://*.youtube.com/*',
          '*://*.youtube-nocookie.com/*',
          '*://*.googlevideo.com/*',
        ],
        // agentic-browsing is not a budget here and its extra probes roughly triple the run.
        onlyCategories: ['performance', 'accessibility', 'best-practices', 'seo'],
      },
    },
    assert: {
      assertions: {
        // Measured on a shared runner, not aspirational: performance dips on CPU contention
        // (77–97 across runs); the other three categories sit at 95–100.
        'categories:performance': ['error', { minScore: 0.6 }],
        'categories:accessibility': ['error', { minScore: 0.9 }],
        'categories:best-practices': ['error', { minScore: 0.9 }],
        'categories:seo': ['error', { minScore: 0.9 }],
      },
    },
    upload: {
      target: 'filesystem',
      outputDir: '.lighthouseci',
    },
  },
}
