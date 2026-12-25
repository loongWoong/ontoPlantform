/** The most recently mounted modal is the one keyboard handlers should act on.
 *  Store renders ConfirmDialog after App, so document order matches the stack. */
export function topModal(): HTMLElement | null {
  if (typeof document === "undefined") return null;
  const modals = document.querySelectorAll<HTMLElement>(
    '[role="dialog"][aria-modal="true"]');
  return modals.length ? modals[modals.length - 1] : null;
}

export function isTopModal(element: Element | null | undefined): boolean {
  return !!element && topModal() === element;
}
