import { useEffect, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { restoreSession, signOut } from "./features/auth/auth.service";
import type { AuthUser } from "./features/auth/types";
import { SignInPage } from "./features/auth/pages/SignInPage";
import { SignUpPage } from "./features/auth/pages/SignUpPage";
import { DashboardPage } from "./features/workspaces/pages/DashboardPage";
import { DocumentLibraryRoute } from "./features/documents/pages/DocumentLibraryRoute";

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
              onAuthenticated={(authenticatedUser) => {
                setUser(authenticatedUser);
                navigate("/app", { replace: true });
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
              onAuthenticated={(authenticatedUser) => {
                setUser(authenticatedUser);
                navigate("/app", { replace: true });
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
            <DashboardPage
              user={user}
              onSignOut={() => void handleSignOut()}
              signOutError={signOutError}
              onOpenWorkspace={(workspace) => navigate(`/app/workspaces/${workspace.id}`)}
            />
          ) : <Navigate to="/sign-in" replace />
        }
      />
      <Route
        path="/app/workspaces/:workspaceId"
        element={
          user ? <DocumentLibraryRoute onBack={() => navigate("/app", { replace: true })} /> : <Navigate to="/sign-in" replace />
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
