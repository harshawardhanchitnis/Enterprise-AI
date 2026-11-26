import { Injectable, computed, signal } from '@angular/core';
import {
  type Status,
  type User,
  fetchAuthConfig,
  fetchMe,
  fetchStatus,
  sessionConfirmed,
  signIn,
  signOut,
  signUp,
  whenSignedOut,
} from './api';

const RETRY_MS = 4000;

/** Who is signed in (when the API requires logins) and what the API reports about the estate. */
@Injectable({ providedIn: 'root' })
export class SessionService {
  /** null until the API's auth configuration is known. */
  readonly auth = signal<{ required: boolean; user: User | null } | null>(null);
  readonly status = signal<Status | null>(null);
  readonly unreachable = signal(false);
  /** Whether people may create their own account on the sign-in page. */
  readonly allowSignup = signal(false);
  /** Roles a self-made account gets (the server leaves out approver by default). */
  readonly signupRoles = signal<string[]>([]);

  readonly user = computed(() => this.auth()?.user ?? null);
  readonly ready = computed(() => {
    const a = this.auth();
    return !!a && (!a.required || !!a.user);
  });
  readonly needsSignIn = computed(() => !!this.auth()?.required && !this.auth()?.user);
  readonly systems = computed(() => Object.keys(this.status()?.systems ?? {}).sort());
  readonly sandboxes = computed(() => this.status()?.sandboxes ?? []);
  readonly memoryOn = computed(() => !!this.status()?.memory?.enabled);

  private started: Promise<void> | null = null;

  constructor() {
    whenSignedOut(() => this.auth.update((a) => (a ? { ...a, user: null } : a)));
  }

  /** Read the auth configuration (and the current user) once; later calls wait for the same load. */
  start(): Promise<void> {
    this.started ??= this.load();
    return this.started;
  }

  private async load(): Promise<void> {
    try {
      const cfg = await fetchAuthConfig();
      this.allowSignup.set(!!cfg.allow_signup);
      this.signupRoles.set(cfg.signup_roles ?? []);
      if (!cfg.required) this.auth.set({ required: false, user: null });
      else {
        // the session cookie, if any, is invisible to the page: ask the API who is signed in
        try {
          const user = (await fetchMe()).user;
          if (user) sessionConfirmed();
          this.auth.set({ required: true, user });
        } catch {
          this.auth.set({ required: true, user: null });
        }
      }
      if (this.ready()) await this.refreshStatus();
    } catch {
      this.unreachable.set(true);
      this.started = null;
      // The API may still be starting (it loads the index and models first): try again shortly.
      setTimeout(() => void this.start(), RETRY_MS);
    }
  }

  async refreshStatus(): Promise<void> {
    try {
      this.status.set(await fetchStatus());
      this.unreachable.set(false);
    } catch {
      this.unreachable.set(true);
    }
  }

  async signIn(username: string, password: string): Promise<User> {
    const user = await signIn(username, password);
    this.auth.set({ required: true, user });
    await this.refreshStatus();
    return user;
  }

  async signUp(username: string, password: string, displayName: string): Promise<User> {
    const user = await signUp(username, password, displayName);
    this.auth.set({ required: true, user });
    await this.refreshStatus();
    return user;
  }

  signOut(): void {
    signOut();
    this.auth.set({ required: true, user: null });
  }

  hasRole(...roles: string[]): boolean {
    const u = this.user();
    return !!u && u.roles.some((r) => roles.includes(r));
  }
}
