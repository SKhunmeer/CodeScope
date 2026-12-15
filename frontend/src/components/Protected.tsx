"use client";

import { useEffect, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { EmptyState, LoadingState } from "./ui";

/**
 * Guards protected pages. Redirects to /login when unauthenticated;
 * shows a clear state when the user belongs to no organization.
 * When ready, renders children(orgId).
 */
export function RequireAuth({
  children,
}: {
  children: (orgId: string) => ReactNode;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const { user, loading, expired, activeOrgId, organizations } = useAuth();

  useEffect(() => {
    if (!loading && !user && !expired) {
      const next = encodeURIComponent(pathname ?? "/app");
      router.replace(`/login?next=${next}`);
    }
  }, [loading, user, expired, router, pathname]);

  if (loading) return <LoadingState label="Checking your session…" />;
  if (!user) return <LoadingState label="Redirecting to sign in…" />;
  if (organizations.length === 0) {
    return (
      <EmptyState
        title="No organization access"
        message="Your account is not a member of any organization yet. Ask an administrator to invite you, then refresh this page."
      />
    );
  }
  if (!activeOrgId) return <LoadingState label="Loading your organization…" />;
  return <>{children(activeOrgId)}</>;
}

/** Query helper kept next to components that need fresh data on focus. */
export function useOverview(orgId: string | null) {
  return useQuery({
    queryKey: ["overview", orgId],
    queryFn: () => api.overview(orgId as string),
    enabled: Boolean(orgId),
  });
}
