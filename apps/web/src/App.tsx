import { useState } from "react";
import { SignInPage } from "./features/auth/pages/SignInPage";
import { SignUpPage } from "./features/auth/pages/SignUpPage";

type AuthView = "sign-in" | "sign-up" | "authenticated";

function App() {
  const [view, setView] = useState<AuthView>("sign-in");

  if (view === "sign-up") {
    return (
      <SignUpPage
        onAuthenticated={() => setView("authenticated")}
        onSignIn={() => setView("sign-in")}
      />
    );
  }

  if (view === "authenticated") {
    return (
      <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <section className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-sm">
          <h1 className="text-xl font-semibold text-slate-900">You're signed in</h1>
          <p className="mt-2 text-sm text-slate-500">Your KnowledgeHub workspace is ready.</p>
          <p className="mt-4 text-xs text-slate-400">The dashboard is the next implementation step.</p>
          <button onClick={() => setView("sign-in")} className="mt-6 text-sm font-medium text-blue-600 hover:text-blue-700">Return to sign in</button>
        </section>
      </main>
    );
  }

  return (
    <SignInPage
      onAuthenticated={() => setView("authenticated")}
      onCreateAccount={() => setView("sign-up")}
    />
  );
}

export default App;
