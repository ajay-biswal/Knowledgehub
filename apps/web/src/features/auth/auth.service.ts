import { apiRequest, setAccessToken } from "../../lib/api-client";
import type { AuthResponse, LoginCredentials, RegisterCredentials, AuthUser } from "./types";

let sessionRestorePromise: Promise<AuthUser | null> | null = null;

function saveSession(response: AuthResponse): AuthUser {
  setAccessToken(response.access_token);
  return response.user;
}

export async function signIn(credentials: LoginCredentials): Promise<AuthUser> {
  const response = await apiRequest<AuthResponse>("/auth/login", {
    method: "POST",
    body: JSON.stringify(credentials),
  });
  return saveSession(response);
}

export async function signUp(credentials: RegisterCredentials): Promise<AuthUser> {
  const response = await apiRequest<AuthResponse>("/auth/register", {
    method: "POST",
    body: JSON.stringify(credentials),
  });
  return saveSession(response);
}

export function restoreSession(): Promise<AuthUser | null> {
  if (!sessionRestorePromise) {
    sessionRestorePromise = apiRequest<AuthResponse>("/auth/refresh", { method: "POST" })
      .then(saveSession)
      .catch(() => {
        setAccessToken(null);
        return null;
      });
  }
  return sessionRestorePromise;
}

export async function signOut(): Promise<void> {
  try {
    await apiRequest<void>("/auth/logout", { method: "POST" });
  } finally {
    setAccessToken(null);
  }
}
