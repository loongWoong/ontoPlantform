/* Progressive accessibility guardrails for the compiled SmartUI renderer. */
(() => {
  const labelQuestion = () => {
    const bar = document.querySelector(".question-bar");
    if (!bar) return false;
    if (!bar.hasAttribute("aria-label")) bar.setAttribute("aria-label", "业务提问");
    return true;
  };

  const start = () => {
    const root = document.getElementById("root");
    if (!root) return;
    const focusables = (scope) => Array.from(scope.querySelectorAll(
      'button:not([disabled]), [href], input:not([disabled]), ' +
      'select:not([disabled]), textarea:not([disabled]), ' +
      '[tabindex]:not([tabindex="-1"])'
    )).filter((el) => el.getClientRects().length > 0);

    const makeGuard = ({ selector, closeSelector, closeLabel, preferredFocus, bindTrigger }) => {
      let current = null;
      let restoreFocus = null;
      const sync = () => {
        const next = document.querySelector(selector);
        if (next === current) return;
        const previous = current;
        current = next;
        if (previous && !previous.isConnected) {
          if (restoreFocus && restoreFocus.isConnected) restoreFocus.focus();
          restoreFocus = null;
          bindTrigger?.(false, previous);
        }
        if (!next) return;
        restoreFocus = document.activeElement instanceof HTMLElement
          ? document.activeElement : null;
        if (!next.hasAttribute("role"))
          next.setAttribute("role", next.tagName === "ASIDE" ? "region" : "dialog");
        if (next.getAttribute("role") === "dialog") next.setAttribute("aria-modal", "true");
        const close = next.querySelector(closeSelector);
        if (close && !close.getAttribute("aria-label"))
          close.setAttribute("aria-label", closeLabel);
        bindTrigger?.(true, next);
        requestAnimationFrame(() => {
          if (!next.isConnected || current !== next) return;
          (preferredFocus?.(next) || focusables(next)[0] || next).focus();
        });
      };
      const handleKey = (event) => {
        const open = document.querySelector(selector);
        if (!open) return;
        if (event.key === "Escape") {
          event.preventDefault();
          open.querySelector(closeSelector)?.click();
          return;
        }
        if (event.key !== "Tab") return;
        const items = focusables(open);
        if (!items.length) return;
        const first = items[0];
        const last = items[items.length - 1];
        const active = document.activeElement;
        if (event.shiftKey && (active === first || !open.contains(active))) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && (active === last || !open.contains(active))) {
          event.preventDefault();
          first.focus();
        }
      };
      return { sync, handleKey };
    };

    const inspectorGuard = makeGuard({
      selector: ".inspector",
      closeSelector: ".inspector-head > .icon-button",
      closeLabel: "关闭编译链路",
    });
    const identityGuard = makeGuard({
      selector: ".identity-popover",
      closeSelector: ".popover-head > button",
      closeLabel: "关闭身份与动作权限",
      preferredFocus: (scope) => scope.querySelector(".identity-option:not([disabled])"),
      bindTrigger: (open, scope) => {
        const trigger = document.querySelector(".role-chip");
        if (!trigger) return;
        if (open) {
          if (!scope.id) scope.id = "identity-popover";
          trigger.setAttribute("aria-controls", scope.id);
          trigger.setAttribute("aria-haspopup", "dialog");
        } else if (trigger.getAttribute("aria-controls")) {
          trigger.removeAttribute("aria-controls");
        }
      },
    });

    const observer = new MutationObserver(() => {
      labelQuestion();
      inspectorGuard.sync();
      identityGuard.sync();
    });
    observer.observe(root, { childList: true, subtree: true });
    labelQuestion();
    inspectorGuard.sync();
    identityGuard.sync();

    document.addEventListener("keydown", (event) => {
      inspectorGuard.handleKey(event);
      identityGuard.handleKey(event);
    }, true);
  };

  if (document.readyState === "loading")
    document.addEventListener("DOMContentLoaded", start, { once: true });
  else start();
})();
