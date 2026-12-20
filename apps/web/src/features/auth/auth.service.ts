import { apiRequest, setAccessToken } from "../../lib/api-client";
import type { AuthResponse, LoginCredentials, RegisterCredentials, AuthUser } from "./types";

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

export async function restoreSession(): Promise<AuthUser> {
  const response = await apiRequest<AuthResponse>("/auth/refresh", { method: "POST" });
  return saveSession(response);
}

export async function signOut(): Promise<void> {
  try {
    await apiRequest<void>("/auth/logout", { method: "POST" });
  } finally {
    setAccessToken(null);
  }
}
