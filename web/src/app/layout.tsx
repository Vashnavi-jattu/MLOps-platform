import type { Metadata } from "next";
import { Suspense } from "react";

import { Nav } from "@/components/Nav";
import { LoadingState } from "@/components/states";

import "./globals.css";

export const metadata: Metadata = {
  title: { default: "MLOPs", template: "%s · MLOPs" },
  description: "Projects, experiments, and models for the MLOPs platform.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en">
      <body>
        <div className="shell">
          <Suspense fallback={null}>
            <Nav />
          </Suspense>
          <main className="content">
            <Suspense fallback={<LoadingState />}>{children}</Suspense>
          </main>
        </div>
      </body>
    </html>
  );
}
