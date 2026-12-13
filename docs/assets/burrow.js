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

  let celebrateTimer = null;
  let celebrating = false;

  copy.addEventListener("click", async () => {
    const code = panels[selected].querySelector("code");
    celebrating = true;
    clearTimeout(celebrateTimer);
    celebrateTimer = setTimeout(() => {
      celebrating = false;
      syncMascot();
    }, 2400);
    syncMascot();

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

  // Mascot idle / excited easter egg (transparent animated WebP)
  const heroArt = document.querySelector(".burrow-hero-art");
  const mascot = heroArt?.querySelector(".burrow-mascot img");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let playing = !reduced.matches;
  let heroVisible = !("IntersectionObserver" in window);
  let stageVisible = !("IntersectionObserver" in window);
  let pointer = false;
  let preloadReaction;
  let reaction;
  let reactionUrl;

  function syncMascot() {
    if (!mascot) return;
    const still = mascot.dataset.still || mascot.getAttribute("src");
    if (!mascot.dataset.still) mascot.dataset.still = still;

    const animated = playing && heroVisible && !document.hidden && !reduced.matches;
    const wantsExcited = animated && (pointer || celebrating || copy.matches(":focus-visible"));
    if (animated && !preloadReaction) {
      preloadReaction = fetch(mascot.dataset.excited, { priority: "low" })
        .then(response => (response.ok ? response.blob() : null))
        .then(blob => {
          reaction = blob;
          syncMascot();
        })
        .catch(() => {});
    }

    const isExcited = Boolean(wantsExcited && reaction);
    if (isExcited && !reactionUrl) reactionUrl = URL.createObjectURL(reaction);
    const src = isExcited ? reactionUrl : animated ? mascot.dataset.idle : mascot.dataset.still;
    if (mascot.getAttribute("src") !== src) {
      mascot.setAttribute("src", src);
    }
    if (!isExcited && reactionUrl) {
      URL.revokeObjectURL(reactionUrl);
      reactionUrl = null;
    }
  }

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

  // Explore the TUI interactive vertical rail + media playback
  const stage = document.querySelector(".burrow-stage-split");
  const viewTabs = stage ? [...stage.querySelectorAll(".burrow-view-tabs [role='tab']")] : [];
  const viewPanels = viewTabs.map(tab => document.getElementById(tab.getAttribute("aria-controls")));
  const stageCode = stage?.querySelector("[data-stage-code]");
  const stageMeta = stage?.querySelector("[data-stage-meta]");
  const stageGuide = stage?.querySelector("[data-stage-guide]");
  const motion = stage?.querySelector(".burrow-motion");
  const video = stage?.querySelector("video");
  let activeView = 0;

  function syncStageMedia() {
    if (!stage) return;
    if (motion) motion.textContent = playing ? "Pause animation" : "Play animation";

    viewPanels.forEach((panel, index) => {
      const isCurrent = index === activeView;
      const animImg = panel.querySelector("img[data-anim]");
      if (animImg) {
        const wantAnim = isCurrent && playing && stageVisible && !document.hidden && !reduced.matches;
        const targetSrc = wantAnim ? animImg.dataset.anim : animImg.dataset.still;
        if (animImg.getAttribute("src") !== targetSrc) {
          animImg.setAttribute("src", targetSrc);
        }
      }
    });

    if (video) {
      const onTopology = activeView === 0;
      if (!onTopology || !playing || !stageVisible || document.hidden || video.error) {
        video.pause();
      } else {
        if (!video.currentSrc && !video.getAttribute("src")) video.src = video.dataset.src;
        video.play().catch(error => {
          if (error.name !== "AbortError" && !video.error) {
            playing = false;
            syncMotion();
          }
        });
      }
    }
  }

  function selectView(index, focus = false) {
    activeView = index;
    viewTabs.forEach((tab, i) => {
      const active = i === index;
      tab.setAttribute("aria-selected", active);
      tab.tabIndex = active ? 0 : -1;
      viewPanels[i].hidden = !active;
    });
    const currentTab = viewTabs[index];
    if (stageCode) stageCode.textContent = currentTab.dataset.header || "";
    if (stageMeta) stageMeta.textContent = currentTab.dataset.meta || "";
    if (stageGuide && currentTab.dataset.guide) stageGuide.setAttribute("href", currentTab.dataset.guide);
    syncStageMedia();
    if (focus) currentTab.focus();
  }

  viewTabs.forEach((tab, index) => {
    tab.addEventListener("click", () => selectView(index));
    tab.addEventListener("keydown", event => {
      const next = {
        ArrowDown: index + 1,
        ArrowUp: index - 1,
        ArrowRight: index + 1,
        ArrowLeft: index - 1,
        Home: 0,
        End: viewTabs.length - 1,
      }[event.key];
      if (next === undefined) return;
      event.preventDefault();
      selectView((next + viewTabs.length) % viewTabs.length, true);
    });
  });

  function syncMotion() {
    syncMascot();
    syncStageMedia();
  }

  if (video) {
    video.addEventListener("playing", () => video.classList.add("has-frame"), { once: true });
    video.addEventListener("error", () => video.classList.remove("has-frame"));
  }
  if (motion) {
    motion.addEventListener("click", () => {
      playing = !playing;
      syncMotion();
    });
    motion.hidden = false;
  }

  reduced.addEventListener("change", () => {
    playing = !reduced.matches;
    syncMotion();
  });
  document.addEventListener("visibilitychange", syncMotion);

  if ("IntersectionObserver" in window) {
    if (heroArt) {
      new IntersectionObserver(([entry]) => {
        heroVisible = entry.isIntersecting;
        syncMascot();
      }).observe(heroArt);
    }
    if (stage) {
      new IntersectionObserver(([entry]) => {
        stageVisible = entry.isIntersecting;
        syncStageMedia();
      }).observe(stage);
    }
  }

  if (viewTabs.length) selectView(0);
  syncMotion();
})();
