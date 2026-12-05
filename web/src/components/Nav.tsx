"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

import { AuthPanel } from "./AuthPanel";

const LINKS = [
  { href: "/", label: "Overview" },
  { href: "/projects", label: "Projects" },
  { href: "/models", label: "Models" },
  { href: "/deployments", label: "Deployments" },
  { href: "/releases", label: "Releases" },
  { href: "/drift", label: "Drift" },
];

export function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

/** Sidebar on wide screens; a collapsible top bar on narrow screens. */
export function Nav() {
  const pathname = usePathname() ?? "/";
  const [open, setOpen] = useState(false);

  return (
    <nav className="nav" aria-label="Main">
      <div className="nav-header">
        <Link href="/" className="brand" onClick={() => setOpen(false)}>
          MLOPs
        </Link>
        <button
          type="button"
          className="nav-toggle"
          aria-expanded={open}
          aria-controls="nav-links"
          onClick={() => setOpen((value) => !value)}
        >
          Menu
        </button>
      </div>
      <ul id="nav-links" className={open ? "nav-links open" : "nav-links"}>
        {LINKS.map((link) => (
          <li key={link.href}>
            <Link
              href={link.href}
              aria-current={isActive(pathname, link.href) ? "page" : undefined}
              onClick={() => setOpen(false)}
            >
              {link.label}
            </Link>
          </li>
        ))}
      </ul>
      <div className={open ? "nav-footer open" : "nav-footer"}>
        <AuthPanel />
      </div>
    </nav>
  );
}
