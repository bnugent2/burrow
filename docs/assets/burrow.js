(() => {
  const title = document.querySelector(".md-header__topic:first-child .md-ellipsis");
  const siteTitle = "Burrow · Transmax internal developer tool";
  if (title?.textContent.trim() === siteTitle) {
    const label = document.createElement("span");
    label.className = "burrow-internal";
    label.textContent = "Transmax internal developer tool";
    title.replaceChildren("Burrow ", label);
  }

  const install = document.querySelector(".burrow-install");
  if (!install) return;

  const tablist = install.querySelector(".burrow-platforms");
  const tabs = [...tablist.querySelectorAll("button")];
  const panels = tabs.map(tab => document.getElementById(tab.getAttribute("aria-controls")));
  const copy = install.querySelector(".burrow-copy");
  const status = install.querySelector('[role="status"]');
  let selected = 0;

  function announce(message, visible = false) {
    status.textContent = message;
    status.classList.toggle("md-visually-hidden", !visible);
  }

  function select(index, focus = false) {
    selected = index;
    tabs.forEach((tab, item) => {
      const active = item === index;
      tab.setAttribute("aria-selected", active);
      tab.tabIndex = active ? 0 : -1;
      panels[item].hidden = !active;
    });
    announce("");
    if (focus) tabs[index].focus();
  }

  tabs.forEach((tab, index) => {
    panels[index].setAttribute("role", "tabpanel");
    panels[index].setAttribute("aria-labelledby", tab.id);
    panels[index].querySelector(".burrow-command-label").hidden = true;
    tab.addEventListener("click", () => select(index));
    tab.addEventListener("keydown", event => {
      const target = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: tabs.length - 1 }[event.key];
      if (target === undefined) return;
      event.preventDefault();
      select((target + tabs.length) % tabs.length, true);
    });
  });
  select(0);
  tablist.hidden = false;
  copy.hidden = false;
  install.classList.add("has-installer-controls");

  copy.addEventListener("click", async () => {
    const code = panels[selected].querySelector("code");
    try {
      await navigator.clipboard.writeText(code.textContent);
      announce("Install command copied.", true);
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code);
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
      announce("Copy the selected command from the code block.", true);
    }
  });

  const stage = document.querySelector(".burrow-showcase");
  const video = stage.querySelector("video");
  const motion = stage.querySelector(".burrow-motion");
  const mascot = stage.querySelector(".burrow-mascot img");
  const still = mascot.getAttribute("src");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let playing = !reduced.matches;
  let visible = !("IntersectionObserver" in window);
  let pointer = false;
  let preloadReaction;
  let reaction;
  let reactionUrl;

  function syncMascot() {
    const animated = playing && visible && !document.hidden && !reduced.matches;
    const wantsExcited = animated && (pointer || copy.matches(":focus-visible"));
    if (animated && !preloadReaction) {
      preloadReaction = fetch(mascot.dataset.excited, { priority: "low" })
        .then(response => response.ok ? response.blob() : null)
        .then(blob => {
          reaction = blob;
          syncMascot();
        })
        .catch(() => {});
    }

    const isExcited = Boolean(wantsExcited && reaction);
    if (isExcited && !reactionUrl) reactionUrl = URL.createObjectURL(reaction);
    const src = isExcited ? reactionUrl : animated ? mascot.dataset.idle : still;
    if (mascot.getAttribute("src") !== src) {
      mascot.classList.toggle("is-excited", isExcited);
      mascot.setAttribute("src", src);
    }
    if (!isExcited && reactionUrl) {
      URL.revokeObjectURL(reactionUrl);
      reactionUrl = null;
    }
  }

  function syncMotion() {
    motion.textContent = playing ? "Pause animation" : "Play animation";
    syncMascot();
    if (!playing || !visible || document.hidden || video.error) {
      video.pause();
      return;
    }
    if (!video.currentSrc && !video.getAttribute("src")) video.src = video.dataset.src;
    video.play().catch(error => {
      if (error.name !== "AbortError" && !video.error) {
        playing = false;
        syncMotion();
      }
    });
  }

  video.addEventListener("playing", () => video.classList.add("has-frame"), { once: true });
  video.addEventListener("error", () => video.classList.remove("has-frame"));
  motion.addEventListener("click", () => {
    playing = !playing;
    syncMotion();
  });
  motion.hidden = false;

  copy.addEventListener("pointerenter", event => {
    pointer = event.pointerType !== "touch";
    syncMascot();
  });
  copy.addEventListener("pointerleave", () => {
    pointer = false;
    syncMascot();
  });
  copy.addEventListener("focus", syncMascot);
  copy.addEventListener("blur", syncMascot);
  reduced.addEventListener("change", () => {
    playing = !reduced.matches;
    syncMotion();
  });
  document.addEventListener("visibilitychange", syncMotion);
  if ("IntersectionObserver" in window) {
    new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      syncMotion();
    }).observe(stage);
  }
  syncMotion();
})();
