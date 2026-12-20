import { useState, type FormEvent } from "react";
import { AuthField } from "../components/AuthField";
import { AuthLayout } from "../components/AuthLayout";
import { signUp } from "../auth.service";
import type { AuthUser } from "../types";

interface SignUpPageProps {
  onAuthenticated: (user: AuthUser) => void;
  onSignIn: () => void;
}

export function SignUpPage({ onAuthenticated, onSignIn }: SignUpPageProps) {
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (password !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }
    if (password.length < 12) {
      setError("Password must contain at least 12 characters.");
      return;
    }
    setIsSubmitting(true);
    try {
      const user = await signUp({ display_name: displayName.trim(), email: email.trim(), password });
      onAuthenticated(user);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to create account.");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <AuthLayout title="Create your account" description="Set up your account to start building your knowledge base."
      footer={<span>Already have an account? <button onClick={onSignIn} className="font-medium text-blue-600 hover:text-blue-700">Sign in</button></span>}>
      <form onSubmit={handleSubmit} className="space-y-4">
        <AuthField label="Full name" name="displayName" autoComplete="name" placeholder="Your name" required maxLength={160} value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
        <AuthField label="Email address" name="email" type="email" autoComplete="email" placeholder="you@company.com" required value={email} onChange={(event) => setEmail(event.target.value)} />
        <AuthField label="Password" name="password" type="password" autoComplete="new-password" minLength={12} maxLength={128} placeholder="At least 12 characters" required value={password} onChange={(event) => setPassword(event.target.value)} />
        <AuthField label="Confirm password" name="confirmPassword" type="password" autoComplete="new-password" placeholder="Re-enter your password" required value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} />
        {error && <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
        <button disabled={isSubmitting} className="h-11 w-full rounded-md bg-blue-600 px-4 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60">{isSubmitting ? "Creating account..." : "Create account"}</button>
      </form>
    </AuthLayout>
  );
}
