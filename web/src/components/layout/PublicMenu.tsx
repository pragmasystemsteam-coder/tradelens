"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import { ThemeSwitch } from "@/components/ui/ThemeSwitch";

// Day 9 (client report issue 15, BUG-03): under 1,024 px the landing header keeps only the
// brand, Sign in and this Menu button; the drawer holds the page sections, Methodology, the
// theme and Start free. It closes on a link, Esc, a click outside or a resize to desktop.
export function PublicMenu({ sections }: { sections: boolean }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const button = useRef<HTMLButtonElement | null>(null);
  const panel = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const desktop = window.matchMedia("(min-width: 1024px)");
    const onChange = () => desktop.matches && setOpen(false);
    desktop.addEventListener("change", onChange);
    return () => desktop.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        button.current?.focus();
      }
    };
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node;
      if (!panel.current?.contains(t) && !button.current?.contains(t)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    panel.current?.querySelector<HTMLElement>("a, button")?.focus();
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
    };
  }, [open]);

  const close = () => setOpen(false);
  return (
    <>
      <button
        ref={button}
        type="button"
        className="menu-button"
        aria-expanded={open}
        aria-controls={id}
        aria-label={open ? "Close menu" : "Open menu"}
        data-testid="menu-button"
        onClick={() => setOpen((o) => !o)}
      >
        <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
          {open ? (
            <path d="M5 5l10 10M15 5L5 15" stroke="currentColor" strokeWidth="1.8" />
          ) : (
            <path d="M3 6h14M3 10h14M3 14h14" stroke="currentColor" strokeWidth="1.8" />
          )}
        </svg>
      </button>
      <div
        ref={panel}
        id={id}
        className="menu-drawer"
        data-open={open ? "" : undefined}
        hidden={!open}
        data-testid="menu-drawer"
      >
        <nav aria-label="Menu">
          {sections && (
            <>
              <a href="#features" onClick={close}>
                Features
              </a>
              <a href="#how-it-works" onClick={close}>
                How it works
              </a>
              <a href="#pricing" onClick={close}>
                Pricing
              </a>
            </>
          )}
          <Link href="/methodology" onClick={close}>
            Methodology
          </Link>
        </nav>
        <div className="menu-drawer__row">
          <span className="muted">Theme</span>
          <ThemeSwitch />
        </div>
        <Link className="button button--block" href="/signup" onClick={close}>
          Start free
        </Link>
      </div>
    </>
  );
}
