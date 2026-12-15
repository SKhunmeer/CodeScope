"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "./api";
import type { MeResponse, Organization } from "./types";

interface AuthState {
  user: MeResponse["user"] | null;
  organizations: Organization[];
  activeOrgId: string | null;
  setActiveOrgId: (id: string) => void;
  loading: boolean;
  /** True when /me returned 401 (session missing/expired). */
  expired: boolean;
  refresh: () => Promise<void>;
  login: (email: string, password: string, redirectTo?: string) => Promise<void>;
  register: (input: { email: string; password: string; displayName?: string; organizationName?: string }, redirectTo?: string) => Promise<void>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

const ORG_STORAGE_KEY = "codescope.activeOrgId";

/** Only same-site absolute paths are valid post-login targets. */
export function safeRedirect(target: string | null | undefined): string {
  if (!target) return "/app";
  if (!target.startsWith("/") || target.startsWith("//")) return "/app";
  if (target.startsWith("/login")) return "/app";
  return target;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<MeResponse["user"] | null>(null);
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [activeOrgId, setActiveOrgIdState] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [expired, setExpired] = useState(false);

  const applyMe = useCallback((me: MeResponse) => {
    setUser(me.user);
    setOrganizations(me.organizations);
    setExpired(false);
    setActiveOrgIdState((current) => {
      const stored =
        typeof window !== "undefined" ? window.localStorage.getItem(ORG_STORAGE_KEY) : null;
      const candidate = current ?? stored;
      const valid = me.organizations.some((org) => org.id === candidate);
      return valid ? candidate : (me.organizations[0]?.id ?? null);
    });
  }, []);

  const refresh = useCallback(async () => {
    try {
      const me = await api.me();
      applyMe(me);
    } catch (error) {
      setUser(null);
      setOrganizations([]);
      setActiveOrgIdState(null);
      if (error instanceof ApiError && error.status === 401) {
        setExpired(true);
      }
    } finally {
      setLoading(false);
    }
  }, [applyMe]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const setActiveOrgId = useCallback((id: string) => {
    setActiveOrgIdState(id);
    try {
      window.localStorage.setItem(ORG_STORAGE_KEY, id);
    } catch {
      // Storage unavailable (private mode): keep in-memory only.
    }
  }, []);

  const login = useCallback(
    async (email: string, password: string, redirectTo?: string) => {
      const csrf = await api.ensureCsrf();
      await api.login(email.trim(), password, csrf);
      await refresh();
      router.push(safeRedirect(redirectTo));
    },
    [refresh, router],
  );

  const register = useCallback(
    async (
      input: { email: string; password: string; displayName?: string; organizationName?: string },
      redirectTo?: string,
    ) => {
      const csrf = await api.ensureCsrf();
      await api.register(
        {
          email: input.email.trim(),
          password: input.password,
          display_name: input.displayName?.trim() || undefined,
          organization_name: input.organizationName?.trim() || undefined,
        },
        csrf,
      );
      await refresh();
      router.push(safeRedirect(redirectTo));
    },
    [refresh, router],
  );

  const logout = useCallback(async () => {
    try {
      await api.logout();
    } catch {
      // Session may already be gone; clear local state regardless.
    }
    setUser(null);
    setOrganizations([]);
    setActiveOrgIdState(null);
    router.push("/login");
  }, [router]);

  const value = useMemo<AuthState>(
    () => ({
      user,
      organizations,
      activeOrgId,
      setActiveOrgId,
      loading,
      expired,
      refresh,
      login,
      register,
      logout,
    }),
    [user, organizations, activeOrgId, setActiveOrgId, loading, expired, refresh, login, register, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
