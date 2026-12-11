# Getting started

[Install Burrow](install.md), then run `burrow` and choose a connection on the home screen. For a quick tour without a broker, run `burrow --demo`.

## Connect a broker

<details class="burrow-walkthrough">
  <summary>Watch the connection setup</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/first-run.webp">
      <img src="assets/walkthroughs/first-run.gif" alt="Burrow’s setup wizard offers kubeconfig, Plato, tmx-cluster, and local RabbitMQ. Choosing local RabbitMQ opens the connection profile." width="1152" height="820" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">Demo mode · Home → Setup → Local RabbitMQ · <a href="assets/walkthroughs/first-run.gif">Open full-size GIF</a></p>
  </div>
</details>

- **Docker** creates a persistent [local RabbitMQ broker](local-docker.md) with Management and Streams.
- **Local RabbitMQ** opens an editable connection profile. The management plugin must be available to browse topology and monitoring. Local defaults use AMQP port 5672 and Management port 15672.
- **Kubeconfig** uses a context in your existing Kubernetes configuration. The [Kubernetes guide](kubernetes.md) also covers Plato and tmx-cluster.
- **Settings → Connection** saves broker URLs, a virtual host, and credentials for future runs. Press ++ctrl+g++ to switch a saved profile or override its virtual host for the current connection.

Use `burrow configure` to reopen setup. In the **Settings** tab, use **Find settings** or press ++f1++ on a field to see its help.

## Watch your first messages

<details class="burrow-walkthrough">
  <summary>Watch a saved capture replay</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/saved-sessions.webp">
      <img src="assets/walkthroughs/saved-sessions.gif" alt="The Sessions view opens a saved capture, searches for an invoice, and replays the captured deliveries locally." width="1152" height="820" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">Demo mode · Sessions → Open capture → Search → Replay · <a href="assets/walkthroughs/saved-sessions.gif">Open full-size GIF</a></p>
  </div>
</details>

1. Open **Topology** and select an exchange, queue, or stream.
2. Use **Tap exchange** for future routed traffic or **Read stream** for a RabbitMQ stream. Reading an existing ordinary queue as a consumer acknowledges its deliveries and removes them.
3. In **Stream**, select a message to inspect its payload and properties. Use **Pause** to hold the visible list and **Follow** to resume scrolling.
4. Set a capture database in **Settings → Preferences** or pass `--database PATH`. Open **Sessions** to search captured messages or replay them locally.

Search with free text or filters such as `header.event=created json.order.region="North QLD"`. See [Inspect and monitor](inspect.md) for routing diagnostics, queue statistics, and active consumers.

## Profiles and preferences

Open **Settings** with ++7++. Enter and save a named broker profile on the **Connection** tab. Use **Connect directly** to switch brokers in the current session. Set **Use this profile on launch** to make it the startup default, or specify `--profile NAME` for a single run.

Profiles accept separate AMQP and management URLs. Supply connection credentials through a username and password environment variable, or enter a password in the masked field and explicitly save the profile. Saved passwords are plaintext in the local settings file, which Burrow creates with mode `0600` where supported. See [Configuration](configuration.md) for the platform-specific paths. Use `--config PATH` to choose another file. Export plans contain target options only.

Use **Find settings** or ++ctrl+f++ to filter all settings tabs. Focus a field to see its effect in the help bar. Press ++question++ or ++f1++ for allowed values, the default, and when the change applies. Use ++f1++ while entering text. An asterisk marks values that differ from the default. **Reset field** or ++ctrl+r++ restores the focused field's default in the form, ready for you to save.

In **Preferences**, open the theme picker and use ++arrow-up++ and ++arrow-down++ to preview themes. The search field filters by name or variant, and **All / Light / Dark** narrows the list. Press ++enter++ to choose the highlighted theme, ++escape++ to revert a preview, and **Save preferences** to keep your choice across launches. An empty capture path disables persistence. `--theme` and `--database` override saved preferences for one run.

**System (auto)** is the default when the settings file has no theme. Burrow prefers the terminal background from `COLORFGBG`, then checks the Windows app appearance setting, macOS appearance, or the Linux desktop portal followed by GNOME settings. `COLORFGBG` is a palette hint and may be unset or inaccurate for customised palettes. Over SSH, Burrow uses the terminal hint and otherwise falls back to dark. Burrow also uses dark when detection has no result or there is no TTY. Probes run in the background with timeouts at launch and when the terminal reports that it has regained focus.
