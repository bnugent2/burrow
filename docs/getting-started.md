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

Start Demo mode with a local capture database.

```bash
burrow --demo --database ./demo.sqlite3
```

1. Press ++1++ to open **Topology**. Select the native stream `commerce.audit`.
2. Choose **Read stream** and enter `first` as the offset.
3. In **Stream**, choose **Pause** to hold the visible list. Select a row to read its payload and properties. Choose **Resume** to return to live traffic. **Follow** controls whether the selection tracks the latest delivery.
4. Choose **Stop** once you have some messages. Open **Sessions**, highlight the capture for `commerce.audit`, and choose **Open session**.
5. Try **Replay** to browse the messages locally. Press ++8++ to look up the same saved session in **Query**.

Use the same capture workflow on a connected broker. Check the source first, since ordinary queue consumption acknowledges deliveries. [Choose a message source](inspect.md#watch-and-inspect-messages) · [Save and replay captures](sessions.md) · [Common workflows](workflows.md)

## Profiles and preferences

Open **Settings** with ++7++. Enter and save a named broker profile on the **Connection** tab. Use **Connect directly** to switch brokers in the current session. Set **Use this profile on launch** to make it the startup default, or specify `--profile NAME` for a single run.

Profiles accept separate AMQP and management URLs. Supply credentials through environment variables, or enter a password in the masked field and save the profile. Burrow stores saved passwords in plaintext and creates the local settings file with mode `0600` where supported. Use `--config PATH` to choose another file. [Settings paths and overrides](configuration.md#files-and-overrides)

Use **Find settings** or ++ctrl+f++ to filter all settings tabs. Focus a field to see its effect in the help bar. Press ++question++ or ++f1++ for allowed values, the default, and when the change applies. Use ++f1++ while entering text. An asterisk marks values that differ from the default. **Reset field** or ++ctrl+r++ restores the focused field's default in the form, ready for you to save.

In **Preferences**, open the theme picker and use ++arrow-up++ and ++arrow-down++ to preview themes. The search field filters by name or variant, and **All / Light / Dark** narrows the list. Press ++enter++ to choose the highlighted theme, ++escape++ to revert a preview, and **Save preferences** to keep your choice across launches. An empty capture path disables persistence. `--theme` and `--database` override saved preferences for one run.

**System (auto)** is the default when the settings file has no theme. Burrow prefers the terminal background from `COLORFGBG`, then checks the Windows app appearance setting, macOS appearance, or the Linux desktop portal followed by GNOME settings. `COLORFGBG` is a palette hint and may be unset or inaccurate for customised palettes. Over SSH, Burrow uses the terminal hint and otherwise falls back to dark. Burrow also uses dark when detection has no result or there is no TTY. Probes run in the background with timeouts at launch and when the terminal reports that it has regained focus.
