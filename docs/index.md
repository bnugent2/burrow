---
title: Overview
hide:
  - navigation
  - toc
---

<div class="burrow-landing" markdown="1">

<div class="burrow-hero" markdown="1">

<div class="burrow-intro" markdown="1">

# RabbitMQ in <span>your terminal.</span>

Trace bindings, inspect live messages, and test Data Platform Delivery Stream messages. Connect through Kubernetes or run a broker locally.

<section class="burrow-install" aria-labelledby="install-burrow">
  <h2 id="install-burrow">Install Burrow</h2>
  <p class="burrow-preview-note" data-pages-url="@PAGES_URL@" data-package-index="@PYPI_INDEX@">
    <strong>Preview only.</strong> Use the published Transmax docs for runnable install commands.
  </p>
  <div class="burrow-platforms" role="tablist" aria-label="Installer platform" hidden>
    <button type="button" role="tab" id="burrow-windows-tab" aria-selected="true" aria-controls="burrow-windows">Windows · PowerShell</button>
    <button type="button" role="tab" id="burrow-unix-tab" aria-selected="false" aria-controls="burrow-unix" tabindex="-1">macOS &amp; Linux</button>
  </div>
  <div class="burrow-command" id="burrow-windows">
    <span class="burrow-command-label">Windows · PowerShell</span>
    <pre><code>@WINDOWS_INSTALL_COMMAND@</code></pre>
  </div>
  <div class="burrow-command" id="burrow-unix">
    <span class="burrow-command-label">macOS &amp; Linux</span>
    <pre><code>@UNIX_INSTALL_COMMAND@</code></pre>
  </div>
  <div class="burrow-install-actions">
    <button class="burrow-copy" type="button" hidden>Copy install command</button>
    <a href="install.md">All install options</a>
  </div>
  <p class="burrow-install-note">Connect to the Transmax network or VPN first.</p>
  <span class="md-visually-hidden" role="status"></span>
</section>

<p class="burrow-demo-command">Then run <code>burrow topology --demo --scenario cycle</code></p>

</div>

<figure class="burrow-showcase">
  <figcaption>
    <a href="topology.md">Live topology</a>
    <span>Offline simulator · cycle scenario</span>
    <button class="burrow-motion" type="button" hidden>Pause animation</button>
  </figcaption>
  <div class="burrow-terminal-capture">
    <img class="burrow-capture" src="assets/walkthroughs/live-topology.svg"
         alt="Burrow’s Live map traces a simulated exchange cycle through queues and consumers" width="1482" height="1026">
    <video muted loop playsinline preload="none" aria-hidden="true"
           data-src="assets/walkthroughs/live-topology.webm" width="960" height="664"></video>
  </div>
  <svg class="burrow-mascot-defs" width="0" height="0" aria-hidden="true" focusable="false">
    <defs>
      <filter id="burrow-mascot-matte" color-interpolation-filters="sRGB">
        <feColorMatrix in="SourceGraphic" type="matrix"
          values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  2.4 2.4 2.4 0 -0.95" result="foreground" />
        <feMorphology in="foreground" operator="dilate" radius="2" result="outline" />
        <feComposite in="SourceGraphic" in2="outline" operator="in" />
      </filter>
    </defs>
  </svg>
  <picture class="burrow-mascot">
    <source media="(prefers-reduced-motion: reduce)" srcset="assets/mascot-hero-still.png">
    <img src="assets/mascot-hero-still.png" data-idle="assets/mascot-hero.gif"
         data-excited="assets/mascot-excited.gif" alt="" width="640" height="360" decoding="async">
  </picture>
</figure>

</div>

<section class="burrow-workflows" aria-labelledby="developer-workflows" markdown="1">

## Developer workflows

<div markdown="1">

[Connect to RabbitMQ](getting-started.md#connect-a-broker)

Use kubeconfig, Plato, or tmx-cluster, or start a local Docker broker.

</div>

<div markdown="1">

[Investigate message flow](inspect.md)

Trace bindings, inspect live messages, and check broker logs or captures.

</div>

<div markdown="1">

[Test a delivery](publish.md)

Publish AMQP or Delivery Stream test messages and verify what arrives.

</div>

</section>

</div>
