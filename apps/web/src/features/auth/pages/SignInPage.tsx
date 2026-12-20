import { useState, type FormEvent } from "react";
import { AuthField } from "../components/AuthField";
import { AuthLayout } from "../components/AuthLayout";
import { signIn } from "../auth.service";
import type { AuthUser } from "../types";

interface SignInPageProps {
  onAuthenticated: (user: AuthUser) => void;
  onCreateAccount: () => void;
}

export function SignInPage({ onAuthenticated, onCreateAccount }: SignInPageProps) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setIsSubmitting(true);
    try {
      const user = await signIn({ email: email.trim(), password });
      onAuthenticated(user);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to sign in.");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <AuthLayout title="Welcome back" description="Sign in to continue to your knowledge workspace."
      footer={<span>Don't have an account? <button onClick={onCreateAccount} className="font-medium text-blue-600 hover:text-blue-700">Create account</button></span>}>
      <form onSubmit={handleSubmit} className="space-y-5">
        <AuthField label="Email address" name="email" type="email" autoComplete="email" placeholder="you@company.com" required value={email} onChange={(event) => setEmail(event.target.value)} />
        <div className="space-y-2">
          <AuthField label="Password" name="password" type={showPassword ? "text" : "password"} autoComplete="current-password" placeholder="Enter your password" required value={password} onChange={(event) => setPassword(event.target.value)} />
          <label className="flex items-center gap-2 text-xs text-slate-500"><input type="checkbox" checked={showPassword} onChange={(event) => setShowPassword(event.target.checked)} /> Show password</label>
        </div>
        {error && <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        <button disabled={isSubmitting} className="h-11 w-full rounded-md bg-blue-600 px-4 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60">{isSubmitting ? "Signing in..." : "Sign in"}</button>
      </form>
    </AuthLayout>
  );
}
