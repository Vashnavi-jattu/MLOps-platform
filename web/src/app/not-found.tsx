import Link from "next/link";

export default function NotFound() {
  return (
    <div className="state state-empty">
      <h3>Page not found</h3>
      <p>The page you asked for does not exist.</p>
      <Link href="/">Back to the overview</Link>
    </div>
  );
}
