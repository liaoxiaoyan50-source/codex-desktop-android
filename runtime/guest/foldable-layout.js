// Sidebar state handling adapted from JasonZheng888's PR #12.
// Android supplies physical folding capability and window insets.
(() => {
  'use strict';

  if (window !== window.top || location.href !== 'app://-/index.html') return;
  const key = '__codexFoldableLayout';
  if (globalThis[key]) return;

  const selector = '[data-app-shell-sidebar-trigger][aria-controls="app-shell-sidebar"][aria-expanded]';
  const preferenceKey = 'codex.android.foldable.sidebar.v1';
  const attribute = 'data-codex-foldable-layout';
  const xiaomiAttribute = 'data-codex-fold18';
  const innerAttribute = 'data-codex-fold18-inner';
  const inner = `html[${innerAttribute}]`;
  const toolbar = '.h-toolbar-sm:has([role="menubar"])';
  const menuButton = '[role="menubar"] [role="menuitem"]';
  const menuPopup = '[data-radix-menubar-content][role="menu"]';
  const menuItem = `${menuPopup} [role^="menuitem"]`;
  const sidebarList = '#app-shell-sidebar [data-sidebar-navigation-root]';
  const regularComposer = '[data-codex-composer][contenteditable="true"]';
  const dotComposer = '.messaging-root [data-composer-markdown][contenteditable="true"]';
  const composer = `:is(${regularComposer}, ${dotComposer})`;
  const chatMessage = ':is([data-user-message-bubble], [data-markdown-text-style="assistant-message"], ' +
    '.messaging-root [data-message-id] :is(.message-body, .message-content-presentation)):not(#app-shell-sidebar *)';
  const footer = '[data-composer-footer-responsive]';
  const footerButton = ':is(button, [role="button"]):not([data-clear-selector-button])';
  const primaryAction = ':is([data-composer-navigation-target="add-context"], [data-dictation-button], ' +
    '[data-composer-voice-start], button[type="submit"], button[data-testid="send-button"])';
  const suggestion = '[data-cumberbatch] > .cumberbatch-content';
  const compact = window.matchMedia('(max-width: 950px)');
  const controller = new AbortController();
  const sheet = document.createElement('style');
  sheet.textContent = `
    html[${attribute}] ${selector} {
      margin-inline-start: var(--codex-foldable-left-inset, 0px) !important;
      min-inline-size: 44px !important;
      min-block-size: 40px !important;
    }
    html[${attribute}] #app-shell-sidebar [data-app-navigation-rail] {
      padding-block-end: max(8px, var(--codex-foldable-bottom-inset, 0px)) !important;
    }
    html[${attribute}] #app-shell-sidebar [data-app-navigation-rail] button {
      min-inline-size: 40px !important;
      min-block-size: 40px !important;
    }
    ${inner} ${chatMessage} {
      --codex-chat-font-size: 22px !important;
      --markdown-font-size: 22px !important;
      --markdown-line-height: calc(22px * 1.56) !important;
      font-size: 22px !important;
      line-height: 1.56 !important;
    }
    ${inner} [data-app-shell-titlebar] .text-conversation-title {
      font-size: 18px !important;
    }
    ${inner} ${composer} {
      font-size: 18px !important;
      line-height: 1.43 !important;
    }
    ${inner} ${regularComposer} {
      min-block-size: 1.73em;
    }
    ${inner} ${footer} ${footerButton} {
      min-block-size: 50px !important;
      min-inline-size: 44px !important;
      font-size: 18px !important;
      line-height: 1.2 !important;
    }
    ${inner} ${footer} ${primaryAction} {
      min-block-size: 58px !important;
      min-inline-size: 58px !important;
    }
    ${inner} ${footer} ${primaryAction} > svg {
      inline-size: 22px;
      block-size: 22px;
    }
    ${inner} [data-composer-dropdown-viewport] :is([role="menuitem"], [role="option"]) {
      min-block-size: 44px;
      font-size: 18px !important;
    }
    ${inner} [data-app-shell-frame] {
      --height-toolbar-sm: 68px !important;
    }
    ${inner} ${toolbar} {
      min-block-size: 68px;
    }
    ${inner} ${toolbar} :is(${selector}, [data-control-group] button) {
      min-block-size: 52px !important;
      min-inline-size: 52px !important;
    }
    ${inner} ${menuButton} {
      min-block-size: 52px !important;
      min-inline-size: 80px !important;
      padding-inline: 14px !important;
      font-size: 18px !important;
      line-height: 1.2;
    }
    ${inner} ${menuButton} span,
    ${inner} ${menuItem} :is(span, kbd) {
      font-size: inherit !important;
    }
    ${inner} ${menuPopup} {
      inline-size: min(410px, calc(100vw - 28px));
      max-block-size: min(72vh, var(--radix-menubar-content-available-height, 72vh));
    }
    ${inner} ${menuItem} {
      min-block-size: 48px;
      padding-block: 9px;
      font-size: 18px !important;
      line-height: 1.35;
    }
    ${inner} ${sidebarList} {
      --text-xs: 18px;
      --text-sm: 18px;
      --text-base: 18px;
      --control-font-size-lg: 18px;
    }
    ${inner} ${sidebarList} [data-thread-title] {
      font-size: 18px !important;
    }
    html[${xiaomiAttribute}] ${composer} [data-cumberbatch] > :not(.cumberbatch-content) {
      display: none !important;
    }
  `;
  const choices = {};
  try {
    const saved = JSON.parse(localStorage.getItem(preferenceKey));
    for (const mode of ['compact', 'expanded']) {
      if (typeof saved?.[mode] === 'boolean') choices[mode] = saved[mode];
    }
  } catch { }

  let profile = null;
  let appliedMode = null;
  let previousButton = null;
  let frame = 0;
  let active = false;
  const mode = () => compact.matches ? 'compact' : 'expanded';

  function button() {
    return [...document.querySelectorAll(selector)].find(element =>
      element.getClientRects().length && !element.disabled &&
      !element.closest('[inert], [aria-hidden="true"]'));
  }

  function remember(surface, expanded) {
    if (choices[surface] === expanded) return;
    choices[surface] = expanded;
    try { localStorage.setItem(preferenceKey, JSON.stringify(choices)); } catch { }
  }

  function editorView(editor) {
    const layout = editor.closest('[data-rich-text-layout]');
    if (!layout) return null;
    const key = Object.getOwnPropertyNames(layout).find(name => name.startsWith('__reactFiber$'));
    for (let fiber = layout[key]; fiber; fiber = fiber.return) {
      const view = fiber.memoizedProps?.composerController?.view;
      if (view?.dom === editor) return view;
    }
    return null;
  }

  function acceptSuggestionTap(event) {
    if (profile?.xiaomi18Fold !== true || !event.isTrusted || event.button !== 0 || event.detail < 1) return;
    const editor = event.target?.closest?.(composer);
    const ghost = editor?.querySelector(suggestion);
    if (!ghost) return;

    // The suggestion is pointer-inert, so use its painted rectangles within the editor.
    const hit = Array.from(ghost.getClientRects()).some(rect =>
      rect.width > 0 && rect.height > 0 && event.clientX >= rect.left && event.clientX < rect.right &&
      event.clientY >= rect.top && event.clientY < rect.bottom);
    if (!hit) return;

    const view = editorView(editor);
    const prediction = view?.state.plugins.find(plugin => /^cumberbatch\$\d*$/.test(plugin.key));
    // Call the draft acceptance handler without routing a key event through the app.
    if (prediction?.props.handleKeyDown?.(view, { key: 'ArrowRight' }) !== true) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    view.focus();
  }

  function sync() {
    frame = 0;
    const root = document.documentElement;
    if (!root || !profile) return;
    if (!sheet.isConnected) (document.head || root).append(sheet);
    root.setAttribute(attribute, mode());
    const ratio = window.devicePixelRatio || 1;
    const xiaomi18Fold = profile.xiaomi18Fold === true;
    // Both inner orientations use different widths from the cover, including in landscape.
    const physicalWidth = Math.round(window.innerWidth * ratio);
    const innerWidth = [1672, 2364].some(width => Math.abs(width - physicalWidth) <= 12);
    root.toggleAttribute(xiaomiAttribute, xiaomi18Fold);
    root.toggleAttribute(innerAttribute, xiaomi18Fold && mode() === 'expanded' && innerWidth);
    const left = Math.min(window.innerWidth / 4, Math.max(0, profile.insets?.left || 0) / ratio);
    const bottom = Math.min(window.innerHeight / 4, Math.max(0, profile.insets?.bottom || 0) / ratio);
    root.style.setProperty('--codex-foldable-left-inset', left + 'px');
    root.style.setProperty('--codex-foldable-bottom-inset', bottom + 'px');

    const trigger = button();
    if (!trigger) return;
    const next = mode();
    if (appliedMode === next && previousButton === trigger) return;
    const expanded = trigger.getAttribute('aria-expanded') === 'true';
    if (appliedMode === null && choices.expanded === undefined) remember('expanded', expanded);
    appliedMode = next;
    previousButton = trigger;
    if (expanded !== (choices[next] ?? (next === 'expanded'))) trigger.click();
  }

  function schedule() {
    if (!frame && active) frame = requestAnimationFrame(sync);
  }

  const observer = new MutationObserver(changes => {
    if (appliedMode === mode() && changes.some(change =>
      change.attributeName === 'aria-expanded' && change.target === previousButton)) {
      remember(appliedMode, previousButton.getAttribute('aria-expanded') === 'true');
    }
    if (!previousButton?.isConnected) schedule();
  });

  globalThis[key] = {
    update(next) {
      if (next?.foldable !== true) return;
      profile = next;
      if (!active) {
        active = true;
        observer.observe(document, {
          childList: true, subtree: true, attributes: true,
          attributeFilter: ['aria-expanded'],
        });
        compact.addEventListener('change', schedule, { signal: controller.signal });
        window.addEventListener('resize', schedule, { signal: controller.signal });
        document.addEventListener('click', acceptSuggestionTap, { capture: true, signal: controller.signal });
      }
      schedule();
    },
    dispose() {
      active = false;
      observer.disconnect();
      controller.abort();
      if (frame) cancelAnimationFrame(frame);
      const root = document.documentElement;
      root?.removeAttribute(attribute);
      root?.removeAttribute(xiaomiAttribute);
      root?.removeAttribute(innerAttribute);
      root?.style.removeProperty('--codex-foldable-left-inset');
      root?.style.removeProperty('--codex-foldable-bottom-inset');
      sheet.remove();
      delete globalThis[key];
    },
  };
})();
