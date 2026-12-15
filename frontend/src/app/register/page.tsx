"use client";

import { Suspense, useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { safeRedirect, useAuth } from "@/lib/auth";
import { ApiError } from "@/lib/api";

const inputClass =
  "mt-1.5 w-full rounded-md border border-zinc-200 bg-white px-3 py-2 text-sm text-zinc-900 outline-none transition placeholder:text-zinc-400 focus:border-blue-500 focus:ring-2 focus:ring-blue-500/20 dark:border-white/10 dark:bg-white/[0.03] dark:text-zinc-100";

function RegisterForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { register, user } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [organizationName, setOrganizationName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const next = safeRedirect(searchParams.get("next"));

  useEffect(() => {
    if (user) router.replace(next);
  }, [user, router, next]);

  if (user) return null;

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    if (!email.trim()) {
      setError("Enter your email address.");
      return;
    }
    if (password.length < 8) {
      setError("Use a password of at least 8 characters.");
      return;
    }
    setSubmitting(true);
    try {
      await register(
        {
          email,
          password,
          displayName: displayName || undefined,
          organizationName: organizationName || undefined,
        },
        next,
      );
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 409) setError("This email is already registered. Try signing in instead.");
        else if (err.status === 503) setError("Account creation is not configured on the server yet.");
        else if (err.code === "network_error")
          setError("Cannot reach the server. Is the backend running?");
        else setError(err.message);
      } else {
        setError("Account creation failed. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-zinc-50 dark:bg-ink-950">
      <header className="flex items-center justify-between px-5 py-4 sm:px-8">
        <Link href="/" className="text-sm font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
          CodeScope
        </Link>
        <Link
          href="/login"
          className="text-sm text-zinc-500 transition hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-zinc-100"
        >
          Sign in →
        </Link>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 pb-16">
        <div className="w-full max-w-sm">
          <h1 className="text-xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
            Create your workspace
          </h1>
          <p className="mt-1.5 text-sm leading-relaxed text-zinc-500 dark:text-zinc-400">
            Registration creates your account and a personal organization where you are the
            owner. You can connect the CodeScope GitHub App right after signing up.
          </p>

          <form
            onSubmit={onSubmit}
            noValidate
            className="mt-6 rounded-lg border border-zinc-200 bg-white p-5 shadow-none dark:border-white/10 dark:bg-ink-900"
          >
            <label htmlFor="email" className="block text-sm font-medium text-zinc-800 dark:text-zinc-200">
              Email
            </label>
            <input
              id="email"
              name="email"
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className={inputClass}
              placeholder="you@example.com"
            />
            <label htmlFor="display-name" className="mt-4 block text-sm font-medium text-zinc-800 dark:text-zinc-200">
              Your name (optional)
            </label>
            <input
              id="display-name"
              name="display_name"
              type="text"
              autoComplete="name"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              className={inputClass}
            />
            <label htmlFor="org-name" className="mt-4 block text-sm font-medium text-zinc-800 dark:text-zinc-200">
              Organization name (optional)
            </label>
            <input
              id="org-name"
              name="organization_name"
              type="text"
              autoComplete="organization"
              value={organizationName}
              onChange={(e) => setOrganizationName(e.target.value)}
              className={inputClass}
              placeholder="Defaults to your name"
            />
            <label htmlFor="password" className="mt-4 block text-sm font-medium text-zinc-800 dark:text-zinc-200">
              Password
            </label>
            <input
              id="password"
              name="password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={inputClass}
            />
            <p className="mt-1.5 text-xs text-zinc-400 dark:text-zinc-500">At least 8 characters.</p>
            {error ? (
              <p role="alert" className="mt-4 text-sm font-medium text-red-600 dark:text-red-400">
                {error}
              </p>
            ) : null}
            <button
              type="submit"
              disabled={submitting}
              className="mt-5 w-full rounded-md bg-zinc-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-zinc-700 disabled:opacity-50 dark:bg-zinc-100 dark:text-zinc-900 dark:hover:bg-white"
            >
              {submitting ? "Creating account…" : "Create account"}
            </button>
            <p className="mt-4 text-xs leading-relaxed text-zinc-400 dark:text-zinc-500">
              Already have an account?{" "}
              <Link href="/login" className="font-medium text-zinc-600 hover:text-zinc-900 dark:text-zinc-300 dark:hover:text-zinc-50">
                Sign in
              </Link>
            </p>
          </form>
        </div>
      </main>
    </div>
  );
}

export default function RegisterPage() {
  return (
    <Suspense fallback={null}>
      <RegisterForm />
    </Suspense>
  );
}
