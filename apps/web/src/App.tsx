import { useEffect, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { restoreSession, signOut } from "./features/auth/auth.service";
import type { AuthUser } from "./features/auth/types";
import { SignInPage } from "./features/auth/pages/SignInPage";
import { SignUpPage } from "./features/auth/pages/SignUpPage";

function AppRoutes() {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isRestoring, setIsRestoring] = useState(true);
  const [signOutError, setSignOutError] = useState<string | null>(null);
  const navigate = useNavigate();

  useEffect(() => {
    let active = true;

    void restoreSession().then((restoredUser) => {
      if (active) {
        setUser(restoredUser);
        setIsRestoring(false);
      }
    });

    return () => {
      active = false;
    };
  }, []);

  async function handleSignOut() {
    setSignOutError(null);
    try {
      await signOut();
      setUser(null);
      navigate("/sign-in", { replace: true });
    } catch {
      setSignOutError("Unable to sign out. Please try again.");
    }
  }

  if (isRestoring) {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-50">
        <p className="text-sm text-slate-500" role="status">Restoring your session...</p>
      </main>
    );
  }

  return (
    <Routes>
      <Route
        path="/sign-in"
        element={
          user ? <Navigate to="/app" replace /> : (
            <SignInPage
              onAuthenticated={() => {
                void restoreSession().then((restoredUser) => {
                  if (restoredUser) setUser(restoredUser);
                  else window.location.assign("/app");
                });
              }}
              onCreateAccount={() => navigate("/sign-up")}
            />
          )
        }
      />
      <Route
        path="/sign-up"
        element={
          user ? <Navigate to="/app" replace /> : (
            <SignUpPage
              onAuthenticated={() => {
                void restoreSession().then((restoredUser) => {
                  if (restoredUser) setUser(restoredUser);
                  else window.location.assign("/app");
                });
              }}
              onSignIn={() => navigate("/sign-in")}
            />
          )
        }
      />
      <Route
        path="/app"
        element={
          user ? (
            <main className="min-h-screen bg-slate-50">
              <header className="border-b border-slate-200 bg-white">
                <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
                  <div className="flex items-center gap-3">
                    <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-violet-600 text-sm font-semibold text-white">K</div>
                    <span className="text-lg font-semibold text-slate-900">KnowledgeHub</span>
                  </div>
                  <button
                    onClick={() => void handleSignOut()}
                    className="rounded-md border border-slate-200 px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
                  >
                    Sign out
                  </button>
                </div>
              </header>
              <section className="mx-auto max-w-6xl px-6 py-12">
                <p className="text-sm font-medium text-violet-600">Workspace</p>
                <h1 className="mt-2 text-2xl font-semibold text-slate-900">
                  Welcome, {user.display_name}
                </h1>
                <p className="mt-2 text-sm text-slate-500">
                  Your KnowledgeHub workspace is ready.
                </p>
                {signOutError && (
                  <p role="alert" className="mt-4 text-sm text-red-700">{signOutError}</p>
                )}
              </section>
            </main>
          ) : <Navigate to="/sign-in" replace />
        }
      />
      <Route path="*" element={<Navigate to={user ? "/app" : "/sign-in"} replace />} />
    </Routes>
  );
}

function App() {
  return (
    <BrowserRouter>
      <AppRoutes />
    </BrowserRouter>
  );
}

export default App;
