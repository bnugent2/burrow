---
title: Overview
hide:
  - navigation
  - toc
---

<div class="burrow-landing">

<section class="burrow-hero" aria-label="Burrow overview">
  <div class="burrow-intro">
    <h1>RabbitMQ in <span>your terminal.</span></h1>
    <p class="burrow-lead">
      Trace bindings, inspect live deliveries, query captures with DuckDB SQL, and test Delivery Stream payloads. Connect through Kubernetes or run a broker locally.
    </p>

    <div class="burrow-install" aria-labelledby="install-burrow">
      <h2 id="install-burrow" class="md-visually-hidden">Install Burrow</h2>
      <p class="burrow-preview-note" data-pages-url="@PAGES_URL@" data-package-index="@PYPI_INDEX@">
        <strong>Preview only.</strong> Use the published Transmax docs for runnable install commands.
      </p>
      <div class="burrow-install-bar">
        <div class="burrow-platforms" role="tablist" aria-label="Installer platform" hidden>
          <button type="button" role="tab" id="burrow-windows-tab" aria-selected="true" aria-controls="burrow-windows">Windows · PowerShell</button>
          <button type="button" role="tab" id="burrow-unix-tab" aria-selected="false" aria-controls="burrow-unix" tabindex="-1">macOS &amp; Linux</button>
        </div>
        <div class="burrow-command-row">
          <div class="burrow-command" id="burrow-windows">
            <span class="burrow-command-label">Windows · PowerShell</span>
            <pre><code>@WINDOWS_INSTALL_COMMAND@</code></pre>
          </div>
          <div class="burrow-command" id="burrow-unix">
            <span class="burrow-command-label">macOS &amp; Linux</span>
            <pre><code>@UNIX_INSTALL_COMMAND@</code></pre>
          </div>
          <button class="burrow-copy" type="button" hidden>Copy command</button>
        </div>
      </div>
      <div class="burrow-install-meta">
        <span class="burrow-demo-command">Then run <code>burrow --demo</code></span>
        <span class="burrow-meta-sep" aria-hidden="true">·</span>
        <a href="install/">All install options</a>
        <span class="burrow-meta-sep" aria-hidden="true">·</span>
        <span class="burrow-install-note">Requires Transmax network or VPN</span>
      </div>
      <span class="md-visually-hidden burrow-copy-status" role="status"></span>
    </div>
  </div>

  <div class="burrow-hero-art">
    <div class="burrow-transmax-badge">
      <span>Built for</span>
      <span class="burrow-transmax-pill">
        <img src="assets/transmax-logo.png" alt="Transmax" width="120" height="22">
      </span>
    </div>

    <div class="burrow-emblem">
      <svg class="burrow-arches" viewBox="0 0 600 560" preserveAspectRatio="xMidYMax slice" fill="none" aria-hidden="true" focusable="false">
        <path class="burrow-arch burrow-arch-outer" pathLength="100" d="M 16 560 V 300 A 284 284 0 0 1 584 300 V 560" />
        <path class="burrow-arch burrow-arch-mid" pathLength="100" d="M 64 560 V 312 A 236 236 0 0 1 536 312 V 560" />
        <path class="burrow-arch burrow-arch-inner" pathLength="100" d="M 112 560 V 324 A 188 188 0 0 1 488 324 V 560" />
        <path class="burrow-arch burrow-arch-core" pathLength="100" d="M 160 560 V 336 A 140 140 0 0 1 440 336 V 560" />
      </svg>

      <a class="burrow-mini-topology" href="#explore-tui" aria-label="Jump to interactive Live Topology preview">
        <span class="burrow-mini-header">
          <span class="burrow-live-dot" aria-hidden="true"></span>
          <span>TOPOLOGY · LIVE</span>
        </span>
        <span class="burrow-mini-route">
          <span class="burrow-mini-node">commerce.events</span>
          <span class="burrow-mini-arrow" aria-hidden="true">→</span>
          <span class="burrow-mini-key">order.created</span>
          <span class="burrow-mini-arrow" aria-hidden="true">→</span>
          <span class="burrow-mini-node is-accent">q.fulfilment</span>
        </span>
      </a>

      <picture class="burrow-mascot">
        <source media="(prefers-reduced-motion: reduce)" srcset="assets/mascot-hero-still.png">
        <img src="assets/mascot-hero-still.png" data-idle="assets/mascot-hero.webp"
             data-excited="assets/mascot-excited.webp" alt="Burrow pixel-art rabbit working at a terminal inside a brick burrow" width="459" height="295" decoding="async">
      </picture>
    </div>
  </div>
</section>

<section class="burrow-stage-split" id="explore-tui" aria-labelledby="explore-tui-heading">
  <div class="burrow-stage-rail">
    <h2 id="explore-tui-heading" class="burrow-rail-label">Explore the TUI</h2>
    <div class="burrow-view-tabs" role="tablist" aria-label="Burrow TUI views" aria-orientation="vertical">
      <button type="button" role="tab" id="view-tab-topology" aria-selected="true" aria-controls="view-panel-topology" data-guide="topology/" data-meta="Offline simulator · cycle scenario" data-header="[1] TOPOLOGY">
        <kbd>1</kbd>
        <span class="burrow-tab-copy">
          <strong>Topology</strong>
          <span>Exchange, binding, and live traffic graph</span>
        </span>
      </button>
      <button type="button" role="tab" id="view-tab-stream" aria-selected="false" aria-controls="view-panel-stream" tabindex="-1" data-guide="inspect/" data-meta="Live capture · JSON &amp; Protobuf decode" data-header="[2] STREAM">
        <kbd>2</kbd>
        <span class="burrow-tab-copy">
          <strong>Stream</strong>
          <span>Live delivery tail, pause, and payload inspector</span>
        </span>
      </button>
      <button type="button" role="tab" id="view-tab-monitor" aria-selected="false" aria-controls="view-panel-monitor" tabindex="-1" data-guide="inspect/#monitor-health" data-meta="Queues, rates, node health &amp; Prometheus" data-header="[5] MONITOR">
        <kbd>5</kbd>
        <span class="burrow-tab-copy">
          <strong>Monitor</strong>
          <span>Queue depth, rates, alarms, and pod logs</span>
        </span>
      </button>
      <button type="button" role="tab" id="view-tab-publish" aria-selected="false" aria-controls="view-panel-publish" tabindex="-1" data-guide="publish/" data-meta="AMQP &amp; Delivery Stream composer" data-header="[6] PUBLISH">
        <kbd>6</kbd>
        <span class="burrow-tab-copy">
          <strong>Publish</strong>
          <span>Delivery Stream composer and saved catalog</span>
        </span>
      </button>
      <button type="button" role="tab" id="view-tab-query" aria-selected="false" aria-controls="view-panel-query" tabindex="-1" data-guide="query/" data-meta="Sandboxed DuckDB SQL · masked JSON paths" data-header="[8] QUERY">
        <kbd>8</kbd>
        <span class="burrow-tab-copy">
          <strong>Query</strong>
          <span>Read-only DuckDB SQL over captured messages</span>
        </span>
      </button>
    </div>
  </div>

  <div class="burrow-stage-viewer">
    <div class="burrow-stage-bar">
      <div class="burrow-stage-title">
        <span class="burrow-stage-code" data-stage-code>[1] TOPOLOGY</span>
        <span class="burrow-stage-meta" data-stage-meta>Offline simulator · cycle scenario</span>
      </div>
      <div class="burrow-stage-controls">
        <button class="burrow-motion" type="button" hidden>Pause animation</button>
        <a class="burrow-stage-guide" data-stage-guide href="topology/">Open guide →</a>
      </div>
    </div>

    <div class="burrow-stage-panels">
      <div class="burrow-view-panel" id="view-panel-topology" role="tabpanel" aria-labelledby="view-tab-topology">
        <div class="burrow-terminal-capture">
          <img class="burrow-capture" src="assets/walkthroughs/live-topology.svg"
               alt="Burrow Live Topology view tracing a simulated exchange cycle through queues and consumers" width="1482" height="1026">
          <video muted loop playsinline preload="none" aria-hidden="true"
                 data-src="assets/walkthroughs/live-topology.webm" width="960" height="664"></video>
        </div>
      </div>

      <div class="burrow-view-panel" id="view-panel-stream" role="tabpanel" aria-labelledby="view-tab-stream" hidden>
        <img class="burrow-capture" src="assets/walkthroughs/topology-and-live.webp"
             data-still="assets/walkthroughs/topology-and-live.webp"
             data-anim="assets/walkthroughs/topology-and-live.gif"
             alt="Burrow Stream view filtering live RabbitMQ deliveries and decoding JSON payloads" width="1152" height="820" loading="lazy" decoding="async">
      </div>

      <div class="burrow-view-panel" id="view-panel-monitor" role="tabpanel" aria-labelledby="view-tab-monitor" hidden>
        <img class="burrow-capture" src="assets/walkthroughs/queue-monitor.webp"
             data-still="assets/walkthroughs/queue-monitor.webp"
             data-anim="assets/walkthroughs/queue-monitor.gif"
             alt="Burrow Monitor view displaying queue depths, consumer counts, and publish/delivery rates" width="1152" height="820" loading="lazy" decoding="async">
      </div>

      <div class="burrow-view-panel" id="view-panel-publish" role="tabpanel" aria-labelledby="view-tab-publish" hidden>
        <img class="burrow-capture" src="assets/walkthroughs/publish-message.webp"
             data-still="assets/walkthroughs/publish-message.webp"
             data-anim="assets/walkthroughs/publish-message.gif"
             alt="Burrow Publish view composing an AMQP and Delivery Stream test payload with destination review" width="1152" height="820" loading="lazy" decoding="async">
      </div>

      <div class="burrow-view-panel" id="view-panel-query" role="tabpanel" aria-labelledby="view-tab-query" hidden>
        <img class="burrow-capture" src="assets/walkthroughs/query-capture.webp"
             data-still="assets/walkthroughs/query-capture.webp"
             data-anim="assets/walkthroughs/query-capture.gif"
             alt="Burrow Query workbench running DuckDB SQL over captured JSON messages with field masking" width="1152" height="773" loading="lazy" decoding="async">
      </div>
    </div>
  </div>
</section>

<nav class="burrow-workflows" aria-label="Core workflows">
  <a class="burrow-workflow-link" href="getting-started/#connect-a-broker">
    <span class="burrow-workflow-title">Connect via K8s or Docker <span aria-hidden="true">→</span></span>
    <span class="burrow-workflow-desc">Use kubeconfig, Plato, tmx-cluster, or a local Docker broker.</span>
  </a>
  <a class="burrow-workflow-link" href="query/">
    <span class="burrow-workflow-title">Query with DuckDB SQL <span aria-hidden="true">→</span></span>
    <span class="burrow-workflow-desc">Run masked JSON Pointer queries over sessions, queues, and streams.</span>
  </a>
  <a class="burrow-workflow-link" href="publish/">
    <span class="burrow-workflow-title">Publish &amp; Delivery Stream <span aria-hidden="true">→</span></span>
    <span class="burrow-workflow-desc">Compose AMQP or Delivery Stream payloads with saved catalogs.</span>
  </a>
</nav>

</div>
