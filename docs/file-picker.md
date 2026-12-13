# Choose files and folders

Use **Browse…** beside a path field. Actions such as **Load file**, **Import**, **Compare file**, and **Save snapshot** open the browser directly.

<details class="burrow-walkthrough">
  <summary>Watch a file import</summary>
  <div class="walkthrough-content">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="assets/walkthroughs/file-picker.webp">
      <img src="assets/walkthroughs/file-picker.gif" alt="The Delivery Stream composer opens the file browser, accepts a pasted path, and loads a JSON payload after confirmation." width="1152" height="773" loading="lazy" decoding="async">
    </picture>
    <p class="walkthrough-caption">With the picker open, supported terminals can insert a path when you drag a file into the window. <a href="assets/walkthroughs/file-picker.gif">Open full-size GIF</a></p>
  </div>
</details>

- Select a folder in the list to open it. Use **Up**, **Home**, or **Working folder** to move around. Enter a path in the location field and press **Go** to jump there.
- Select a file and choose **Open**. For a save, browse to a folder, enter a filename, and choose **Use filename**. For a folder field, choose **Choose folder**.
- With the picker open, drag a file or folder into the terminal, or paste a path into the location field. Review the path before confirming. If your terminal inserts dropped paths as keystrokes, focus the location field and select its current text before dropping. If your terminal sends no path on drop, use Browse or paste the path yourself.
- Choose **System dialog…** from a desktop session to use its file browser. Burrow uses Windows file dialogs, macOS file dialogs, or Zenity or KDialog on Linux when one is available. The in-terminal browser also works in headless and SSH sessions, using the filesystem where Burrow runs.

The picker accepts one path at a time, including paths with spaces and local `file://` links. Confirm the path before an import or save runs. Workflow exports preserve existing files. In Settings, choose **Save preferences** or **Save profile** to keep the selected path.

In scripts, pass paths directly to [CLI arguments](cli.md).

## Terminal support

Drag-and-drop behavior depends on the terminal emulator and platform. For example, macOS Terminal can insert a file's path when you drag it in from Finder. Textual receives a paste event when a terminal forwards the drop using bracketed paste. Windows Terminal versions with path translation can convert Explorer paths for WSL. [macOS Terminal file paths](https://support.apple.com/guide/terminal/specify-files-and-folders-apd3cf6fe02-3ec8-48f1-98f0-7a7fda1a5cce/mac), [Textual paste events](https://textual.textualize.io/events/paste/), [Windows Terminal path translation](https://learn.microsoft.com/en-us/windows/terminal/customize-settings/profile-advanced#path-translation)
