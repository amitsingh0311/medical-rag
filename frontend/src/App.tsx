import { lazy, Suspense, createContext, useContext, useEffect, useState, type ReactNode } from 'react';
import { Link, Navigate, NavLink, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useForm } from 'react-hook-form';
import { zodResolver } from '@hookform/resolvers/zod';
import { Activity, ArrowLeft, ArrowRight, BookOpen, Building2, Check, ChevronDown, ChevronLeft, CircleHelp, Clock3, FileText, HeartPulse, History, Hospital, LayoutDashboard, LogOut, Menu, MessageCircle, MoreHorizontal, Plus, Search, ShieldCheck, Sparkles, Users, X } from 'lucide-react';
import { api, ApiError, type Account, type Hospital as HospitalRecord, type Invitation, type Member, type Session } from './api';
import { emailSchema, forgotSchema, inviteSchema, loginSchema, setPasswordSchema } from './forms';
import { useWorkspace } from './store';
import DocumentsPage from './DocumentsPage';
import ChatPage from './ChatPage';
import type { z } from 'zod';

type LoginForm = z.infer<typeof loginSchema>;
type InviteForm = z.infer<typeof inviteSchema>;
type PasswordForm = z.infer<typeof setPasswordSchema>;
const AccountContext = createContext<Account | null>(null);
const q = { account: ['account'], sessions: ['sessions'], members: (id: string) => ['members', id], invites: (id: string) => ['invitations', id], hospitals: ['platform-hospitals'], currentHospital: ['current-hospital'] };

function getToken(): string { return new URLSearchParams(window.location.hash.slice(1)).get('token') ?? ''; }
function getMessage(error: unknown): string {
  if (error instanceof ApiError && error.requestId) return `${error.message} (Request ID: ${error.requestId})`;
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.';
}

function AuthFrame({ children, eyebrow = 'SECURE HEALTHCARE WORKSPACE' }: { children: ReactNode; eyebrow?: string }) {
  return <main className="auth-page"><div className="auth-art"><div className="brand brand-light"><span className="brand-mark"><HeartPulse size={19} /></span><span>Care<span className="brand-muted">bridge</span></span></div><div className="art-copy"><span className="eyebrow">{eyebrow}</span><h1>Knowledge that supports better care.</h1><p>A secure workspace for your hospital's approved clinical knowledge.</p></div><div className="art-orbit orbit-one"/><div className="art-orbit orbit-two"/><div className="art-note"><ShieldCheck size={17}/><span>Protected hospital workspace</span></div></div><section className="auth-panel"><div className="auth-brand-mobile"><div className="brand"><span className="brand-mark"><HeartPulse size={19} /></span><span>Care<span className="brand-muted">bridge</span></span></div></div>{children}<p className="auth-foot">For authorized healthcare teams <span>-</span> Secure access</p></section></main>;
}

function AuthHeading({ title, text }: { title: string; text: string }) { return <div className="auth-heading"><span className="eyebrow">WELCOME</span><h2>{title}</h2><p>{text}</p></div>; }
function Field({ label, error, ...props }: React.InputHTMLAttributes<HTMLInputElement> & { label: string; error?: string }) { return <label className="field"><span>{label}</span><input {...props} aria-invalid={Boolean(error)} />{error && <small className="field-error">{error}</small>}</label>; }
function FormAlert({ message }: { message: string | null }) { return message ? <div className="alert" role="alert">{message}</div> : null; }

function LoginPage() {
  const nav = useNavigate(); const client = useQueryClient(); const [showPassword, setShowPassword] = useState(false);
  const form = useForm<LoginForm>({ resolver: zodResolver(loginSchema), defaultValues: { email: '', password: '' } });
  const mutation = useMutation({ mutationFn: (body: LoginForm) => api<{ status: string }>('/auth/login', { method: 'POST', body: JSON.stringify(body) }), onSuccess: async () => { await client.invalidateQueries({ queryKey: q.account }); nav('/app'); } });
  return <AuthFrame><AuthHeading title="Sign in to your workspace" text="Use your hospital account to continue."/><form className="auth-form" onSubmit={form.handleSubmit((values) => mutation.mutate(values))} noValidate>
    <FormAlert message={mutation.error ? getMessage(mutation.error) : null}/>
    <Field label="Work email" type="email" autoComplete="username" placeholder="you@hospital.org" {...form.register('email')} error={form.formState.errors.email?.message}/>
    <label className="field"><span>Password</span><div className="password-wrap"><input type={showPassword ? 'text' : 'password'} autoComplete="current-password" placeholder="Enter your password" aria-invalid={Boolean(form.formState.errors.password)} {...form.register('password')}/><button className="text-button password-toggle" type="button" onClick={() => setShowPassword(!showPassword)}>{showPassword ? 'Hide' : 'Show'}</button></div>{form.formState.errors.password?.message && <small className="field-error">{form.formState.errors.password.message}</small>}</label>
    <div className="form-row"><span className="muted">Secure access for verified members</span><Link className="link" to="/forgot-password">Forgot password?</Link></div>
    <button className="button primary full" disabled={mutation.isPending}>{mutation.isPending ? 'Signing in...' : 'Sign in'}<ArrowRight size={16}/></button>
  </form><div className="auth-divider"><span/></div><div className="auth-assist"><div className="assist-icon"><CircleHelp size={17}/></div><p><strong>Need access?</strong><br/>Ask your hospital administrator for an invitation.</p></div></AuthFrame>;
}

function ForgotPage() {
  const form = useForm<{ email: string }>({ resolver: zodResolver(forgotSchema), defaultValues: { email: '' } });
  const mutation = useMutation({ mutationFn: (body: { email: string }) => api<{ message: string }>('/auth/forgot-password', { method: 'POST', body: JSON.stringify(body) }) });
  return <AuthFrame eyebrow="ACCOUNT RECOVERY"><Link to="/login" className="back-link"><ArrowLeft size={15}/> Back to sign in</Link><AuthHeading title="Reset your password" text="Enter your work email and, if an account matches, we'll send reset instructions."/><form className="auth-form" onSubmit={form.handleSubmit((values) => mutation.mutate(values))} noValidate><FormAlert message={mutation.error ? getMessage(mutation.error) : null}/><Field label="Work email" type="email" placeholder="you@hospital.org" {...form.register('email')} error={form.formState.errors.email?.message}/><button className="button primary full" disabled={mutation.isPending}>{mutation.isPending ? 'Sending...' : 'Send reset instructions'}<ArrowRight size={16}/></button>{mutation.isSuccess && <div className="success-note" role="status"><Check size={17}/>{mutation.data.message}</div>}</form></AuthFrame>;
}

function SetPasswordPage({ kind }: { kind: 'invite' | 'reset' }) {
  const nav = useNavigate(); const [token] = useState(getToken); const [reveal, setReveal] = useState(false);
  const form = useForm<PasswordForm>({ resolver: zodResolver(setPasswordSchema), defaultValues: { password: '', confirm: '' } });
  const mutation = useMutation({ mutationFn: (data: PasswordForm) => api<{ message?: string; status?: string }>(kind === 'invite' ? '/auth/accept-invitation' : '/auth/reset-password', { method: 'POST', body: JSON.stringify({ token, password: data.password }) }), onSuccess: () => { window.history.replaceState(null, '', window.location.pathname); } });
  if (!token) return <AuthFrame eyebrow={kind === 'invite' ? 'INVITATION' : 'ACCOUNT RECOVERY'}><div className="state-icon warn"><Clock3 size={24}/></div><AuthHeading title="This link is unavailable" text="The link may have expired or already been used. Ask your administrator for a new invitation or request another password reset."/><Link className="button primary full button-link" to={kind === 'invite' ? '/login' : '/forgot-password'}>Continue<ArrowRight size={16}/></Link></AuthFrame>;
  if (mutation.isSuccess) return <AuthFrame><div className="state-icon"><Check size={24}/></div><AuthHeading title={kind === 'invite' ? 'Your account is ready' : 'Password updated'} text={kind === 'invite' ? 'Your invitation has been accepted. Sign in to continue to your hospital workspace.' : 'Your password has been changed and existing sessions have been revoked.'}/><button className="button primary full" onClick={() => nav('/login')}>Go to sign in<ArrowRight size={16}/></button></AuthFrame>;
  return <AuthFrame eyebrow={kind === 'invite' ? 'INVITATION' : 'ACCOUNT RECOVERY'}><Link to="/login" className="back-link"><ArrowLeft size={15}/> Back to sign in</Link><AuthHeading title={kind === 'invite' ? 'Set up your account' : 'Choose a new password'} text="Create a strong password with at least 12 characters."/><form className="auth-form" onSubmit={form.handleSubmit((values) => mutation.mutate(values))} noValidate><FormAlert message={mutation.error ? getMessage(mutation.error) : null}/>{(['password','confirm'] as const).map((name) => <Field key={name} label={name === 'password' ? 'New password' : 'Confirm password'} type={reveal ? 'text' : 'password'} autoComplete={name === 'password' ? 'new-password' : 'new-password'} placeholder={name === 'password' ? 'At least 12 characters' : 'Re-enter your password'} {...form.register(name)} error={form.formState.errors[name]?.message}/>)}<button type="button" className="text-button reveal-toggle" onClick={() => setReveal(!reveal)}>{reveal ? 'Hide passwords' : 'Show passwords'}</button><button className="button primary full" disabled={mutation.isPending}>{mutation.isPending ? 'Saving...' : kind === 'invite' ? 'Accept invitation' : 'Update password'}<ArrowRight size={16}/></button></form></AuthFrame>;
}

type NavItem = { label: string; to: string; icon: typeof LayoutDashboard; permission?: string; group: string; platform?: boolean };
const navItems: NavItem[] = [
  { label: 'Overview', to: '/app', icon: LayoutDashboard, group: 'WORKSPACE' },
  { label: 'Medical chat', to: '/app/chat', icon: MessageCircle, permission: 'chat.use', group: 'WORKSPACE' },
  { label: 'History', to: '/app/history', icon: History, permission: 'chat.use', group: 'WORKSPACE' },
  { label: 'Knowledge base', to: '/app/knowledge', icon: BookOpen, permission: 'knowledge_base.read', group: 'LIBRARY' },
  { label: 'Documents', to: '/app/documents', icon: FileText, permission: 'document.read', group: 'LIBRARY' },
  { label: 'Answer feedback', to: '/app/feedback', icon: Activity, permission: 'feedback.review', group: 'ADMINISTRATION' },
  { label: 'User management', to: '/app/users', icon: Users, permission: 'membership.read', group: 'ADMINISTRATION' },
  { label: 'Hospital settings', to: '/app/settings/hospital', icon: Hospital, permission: 'hospital.read', group: 'ADMINISTRATION' },
  { label: 'Usage analytics', to: '/app/analytics', icon: Activity, permission: 'hospital.settings.manage', group: 'ADMINISTRATION' },
  { label: 'Evaluation', to: '/app/evaluation', icon: ShieldCheck, group: 'ADMINISTRATION' },
  { label: 'Platform hospitals', to: '/app/platform', icon: Building2, group: 'PLATFORM', platform: true },
];

function Shell({ account, children }: { account: Account; children: ReactNode }) {
  const client = useQueryClient(); const nav = useNavigate(); const location = useLocation(); const [menuOpen, setMenuOpen] = useState(false);
  const { hospitalId, setHospitalId } = useWorkspace();
  const memberships = account.memberships;
  useEffect(() => { if (memberships.length && (!hospitalId || !memberships.some((m) => m.hospital_id === hospitalId))) setHospitalId(memberships[0]!.hospital_id); else if (!memberships.length) setHospitalId(null); }, [memberships, hospitalId, setHospitalId]);
  const activeMembership = memberships.find((m) => m.hospital_id === hospitalId) ?? memberships[0];
  const permissionSet = new Set(activeMembership?.permissions ?? []);
  const platformQuery = useQuery({ queryKey: q.hospitals, queryFn: () => api<HospitalRecord[]>('/platform/hospitals') });
  const visible = navItems.filter((item) => item.platform ? (platformQuery.isSuccess || location.pathname.startsWith(item.to)) : !item.permission || permissionSet.has(item.permission));
  const logout = useMutation({ mutationFn: () => api('/auth/logout', { method: 'POST' }), onSettled: async () => { setHospitalId(null); await client.clear(); nav('/login'); } });
  const switchHospital = (id: string) => { setHospitalId(id); void client.invalidateQueries(); };
  const groups = [...new Set(visible.map((item) => item.group))];
  return <div className="app-shell"><aside className={`sidebar ${menuOpen ? 'sidebar-open' : ''}`}><div className="sidebar-top"><Link className="brand" to="/app"><span className="brand-mark"><HeartPulse size={19}/></span><span>Care<span className="brand-muted">bridge</span></span></Link><button className="icon-button sidebar-close" aria-label="Close navigation" onClick={() => setMenuOpen(false)}><X size={18}/></button></div><div className="workspace-label">YOUR WORKSPACE</div><label className="hospital-select-wrap"><Building2 size={16}/><select aria-label="Select hospital" value={activeMembership?.hospital_id ?? ''} disabled={memberships.length < 2} onChange={(event) => switchHospital(event.target.value)}>{memberships.map((m) => <option value={m.hospital_id} key={m.hospital_id}>{m.hospital_name}</option>)}</select><ChevronDown size={15}/></label><nav className="side-nav" aria-label="Main navigation">{groups.map((group) => <div className="nav-group" key={group}><span className="nav-group-label">{group}</span>{visible.filter((item) => item.group === group).map((item) => <NavLink key={item.to} end={item.to === '/app'} to={item.to} onClick={() => setMenuOpen(false)} className={({ isActive }) => `nav-link${isActive ? ' active' : ''}`}><item.icon size={17}/><span>{item.label}</span></NavLink>)}</div>)}</nav><div className="sidebar-bottom"><div className="help-card"><div className="help-icon"><CircleHelp size={17}/></div><strong>Need a hand?</strong><p>Contact your hospital administrator for workspace access.</p></div><div className="profile-mini"><div className="avatar">{account.email.slice(0,1).toUpperCase()}</div><div className="profile-mini-text"><strong>{account.email.split('@')[0]}</strong><span>{activeMembership?.roles[0]?.replaceAll('_',' ') ?? 'Platform administrator'}</span></div><button className="icon-button logout-button" title="Sign out" onClick={() => logout.mutate()} disabled={logout.isPending}><LogOut size={16}/></button></div></div></aside><div className={`mobile-scrim${menuOpen ? ' shown' : ''}`} onClick={() => setMenuOpen(false)}/><section className="main-column"><header className="topbar"><button className="icon-button mobile-menu" aria-label="Open navigation" onClick={() => setMenuOpen(true)}><Menu size={20}/></button><div className="breadcrumb"><span>{activeMembership?.hospital_name ?? 'Platform workspace'}</span><ChevronLeft className="crumb-sep" size={13}/><span className="crumb-current">{navItems.find((item) => item.to === location.pathname)?.label ?? 'Workspace'}</span></div><div className="topbar-right"><span className="secure-label"><span className="online-dot"/> Secure session</span><Link to="/app/profile" className="topbar-avatar" aria-label="Profile and security settings">{account.email.slice(0,1).toUpperCase()}</Link></div></header><main className="content-area" key={location.pathname}>{children}</main><footer className="app-footer"><span>Carebridge workspace</span><span>Secure access for approved hospital knowledge</span></footer></section></div>;
}

function RequireAuth() {
  const accountQuery = useQuery({ queryKey: q.account, queryFn: () => api<Account>('/auth/me') });
  const location = useLocation();
  if (accountQuery.isPending) return <div className="full-loader"><div className="loader-mark"><HeartPulse size={23}/></div><span>Opening your workspace…</span></div>;
  if (accountQuery.isError && accountQuery.error instanceof ApiError && accountQuery.error.status === 401) return <Navigate to="/login" replace state={{ from: location.pathname }}/>;
  if (accountQuery.isError) return <div className="full-loader"><div className="state-icon warn"><CircleHelp size={22}/></div><h2>Workspace unavailable</h2><p>{getMessage(accountQuery.error)}</p><button className="button secondary" onClick={() => void accountQuery.refetch()}>Try again</button></div>;
  const account = accountQuery.data;
  const canEnter = account.memberships.length > 0 || location.pathname === '/app/platform';
  return <Shell account={account}><AccountContext.Provider value={account}>{canEnter ? <Outlet/> : <div className="empty-membership"><div className="state-icon"><Building2 size={22}/></div><h1>No active hospital workspace</h1><p>Your account has no active hospital membership. Contact a platform administrator for access.</p><button className="button secondary" onClick={() => window.location.reload()}>Check access again</button></div>}</AccountContext.Provider></Shell>;
}

function AccountDashboard() {
  const account = useContext(AccountContext);
  return account ? <Dashboard account={account}/> : null;
}

function AccountProfile() {
  const account = useContext(AccountContext);
  return account ? <ProfilePage account={account}/> : null;
}

function AccountDocuments() {
  const account = useContext(AccountContext);
  return account ? <DocumentsPage account={account}/> : null;
}

function PageHeading({ eyebrow, title, subtitle, action }: { eyebrow: string; title: string; subtitle: string; action?: React.ReactNode }) { return <div className="page-heading"><div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p>{subtitle}</p></div>{action}</div>; }
function Dashboard({ account }: { account: Account }) {
  const active = account.memberships.find((m) => m.hospital_id === useWorkspace.getState().hospitalId) ?? account.memberships[0];
  return <><PageHeading eyebrow="WORKSPACE OVERVIEW" title="Good day" subtitle={`Welcome to ${active?.hospital_name ?? 'your workspace'}. Your hospital knowledge workspace is ready.`}/><div className="welcome-card"><div className="welcome-content"><div className="welcome-badge"><Sparkles size={14}/> A calmer way to find guidance</div><h2>Start with trusted knowledge.</h2><p>When your hospital's knowledge services are ready, this is where you'll ask questions and explore approved sources.</p><div className="welcome-meta"><span><ShieldCheck size={15}/> Hospital scoped</span><span><Check size={15}/> Authorized access</span></div></div><div className="welcome-graphic"><div className="graphic-circle"><BookOpen size={39}/></div><div className="graphic-orbit g-orbit-a"/><div className="graphic-orbit g-orbit-b"/><span className="graphic-spark spark-a">*</span><span className="graphic-spark spark-b">*</span></div></div><div className="section-title-row"><div><span className="eyebrow">YOUR WORKSPACE</span><h2>What's available</h2></div><span className="quiet-status"><span className="online-dot"/> Account connected</span></div><div className="feature-grid"><div className="feature-card"><span className="feature-icon teal"><MessageCircle size={19}/></span><div><h3>Medical chat</h3><p>Evidence grounded answers will be available when the chat service is implemented.</p></div><span className="status-pill planned">Coming soon</span></div><div className="feature-card"><span className="feature-icon blue"><FileText size={19}/></span><div><h3>Knowledge library</h3><p>Approved hospital documents will appear once document services are available.</p></div><span className="status-pill planned">Coming soon</span></div><div className="feature-card"><span className="feature-icon violet"><Activity size={19}/></span><div><h3>Workspace insights</h3><p>Hospital administrators can inspect latency, provider usage and document jobs.</p></div>{active?.permissions.includes('hospital.settings.manage') && <Link className="text-button" to="/app/analytics">View analytics</Link>}</div></div></>;
}

function Unavailable({ title, subtitle, icon: Icon, reason }: { title: string; subtitle: string; icon: typeof LayoutDashboard; reason: string }) { return <><PageHeading eyebrow="WORKSPACE" title={title} subtitle={subtitle}/><div className="empty-feature"><div className="empty-illustration"><div className="illustration-ring ring-large"/><div className="illustration-ring ring-small"/><div className="illustration-icon"><Icon size={27}/></div><span className="illustration-star">*</span><span className="illustration-dot"/></div><span className="status-pill planned">Not available yet</span><h2>This space is being prepared</h2><p>{reason}</p><Link className="button secondary" to="/app"><ArrowLeft size={15}/> Back to overview</Link></div></>; }

const OperationsPage = lazy(() => import('./OperationsPage'));

function OperationsRoute() {
  const account = useContext(AccountContext);
  const hospital = useWorkspace((state) => state.hospitalId);
  const member = account?.memberships.find((item) => item.hospital_id === hospital);
  if (!hospital || !member?.permissions.includes('hospital.settings.manage')) {
    return <p role="alert">Hospital administrator access is required.</p>;
  }
  return <Suspense fallback={<p role="status">Loading analytics...</p>}>
    <OperationsPage key={account?.id + '/' + hospital} owner={account?.id ?? ''} hospital={hospital}/>
  </Suspense>;
}

const FeedbackPage = lazy(() => import('./FeedbackPage'));

function FeedbackRoute() {
  const account = useContext(AccountContext);
  const hospital = useWorkspace((state) => state.hospitalId);
  const member = account?.memberships.find((item) => item.hospital_id === hospital);
  if (!hospital || !member?.permissions.includes('feedback.review')) {
    return <p role="alert">Feedback review permission is required.</p>;
  }
  return <Suspense fallback={<p role="status">Loading reviews...</p>}><FeedbackPage key={account?.id + '/' + hospital} owner={account?.id ?? ''} hospital={hospital}/></Suspense>;
}

function MedicalChatRoute() {
  const account = useContext(AccountContext);
  const hospitalId = useWorkspace((state) => state.hospitalId);
  const membership = account?.memberships.find((item) => item.hospital_id === hospitalId);
  if (!membership?.permissions.includes('chat.use') || !membership.permissions.includes('knowledge_base.read')) {
    return <Unavailable title="Medical chat" subtitle="Grounded answers from your hospital’s approved knowledge" icon={MessageCircle} reason="Your current membership does not include permission to use chat and read a knowledge base."/>;
  }
  return <ChatPage canPreview={membership.permissions.includes("document.read")} key={account?.id + "/" + hospitalId} ownerId={account?.id ?? ""}/>;
}

function UsersPage() {
  const client = useQueryClient(); const hospitalId = useWorkspace((state) => state.hospitalId); const [inviteOpen, setInviteOpen] = useState(false);
  const account = useQuery({ queryKey: q.account, queryFn: () => api<Account>('/auth/me') }).data;
  const membership = account?.memberships.find((m) => m.hospital_id === hospitalId);
  const canRead = membership?.permissions.includes('membership.read') ?? false;
  const canInvite = membership?.permissions.includes('membership.invite') ?? false;
  const canManage = membership?.permissions.includes('membership.manage') ?? false;
  const members = useQuery({ queryKey: q.members(hospitalId ?? ''), queryFn: () => api<Member[]>('/users', {}, hospitalId ?? undefined), enabled: Boolean(hospitalId && canRead) });
  const invitations = useQuery({ queryKey: q.invites(hospitalId ?? ''), queryFn: () => api<Invitation[]>('/users/invitations', {}, hospitalId ?? undefined), enabled: Boolean(hospitalId && canManage) });
  const form = useForm<InviteForm>({ resolver: zodResolver(inviteSchema), defaultValues: { email: '', role: 'doctor' } });
  const invite = useMutation({ mutationFn: (values: InviteForm) => api('/users/invite', { method: 'POST', body: JSON.stringify(values) }, hospitalId ?? undefined), onSuccess: async () => { await client.invalidateQueries({ queryKey: q.invites(hospitalId ?? '') }); form.reset(); setInviteOpen(false); } });
  const changeStatus = useMutation({ mutationFn: ({ userId, status }: { userId: string; status: string }) => api(`/users/${userId}`, { method: 'PATCH', body: JSON.stringify({ status }) }, hospitalId ?? undefined), onSuccess: () => client.invalidateQueries({ queryKey: q.members(hospitalId ?? '') }) });
  const revokeInvite = useMutation({ mutationFn: (id: string) => api(`/users/invitations/${id}`, { method: 'DELETE' }, hospitalId ?? undefined), onSuccess: () => client.invalidateQueries({ queryKey: q.invites(hospitalId ?? '') }) });
  if (!canRead) return <Unavailable title="User management" subtitle="Manage access for your hospital workspace" icon={Users} reason="Your current membership does not include the permission to view hospital members."/>;
  return <><PageHeading eyebrow="ADMINISTRATION" title="People & access" subtitle="Manage hospital memberships and invitation status." action={canInvite ? <button className="button primary" onClick={() => setInviteOpen(!inviteOpen)}><Plus size={16}/>{inviteOpen ? 'Close invite' : 'Invite a member'}</button> : undefined}/>{inviteOpen && <form className="invite-panel" onSubmit={form.handleSubmit((values) => invite.mutate(values))}><div className="invite-panel-title"><div><span className="eyebrow">NEW INVITATION</span><h2>Invite a colleague</h2></div><button type="button" className="icon-button" aria-label="Close" onClick={() => setInviteOpen(false)}><X size={17}/></button></div><FormAlert message={invite.error ? getMessage(invite.error) : null}/><div className="invite-fields"><Field label="Work email" type="email" placeholder="colleague@hospital.org" {...form.register('email')} error={form.formState.errors.email?.message}/><label className="field"><span>Workspace role</span><select className="select-input" {...form.register('role')}><option value="doctor">Doctor</option><option value="hospital_staff">Hospital staff</option><option value="hospital_admin">Hospital administrator</option></select>{form.formState.errors.role?.message && <small className="field-error">{form.formState.errors.role.message}</small>}</label><button className="button primary invite-submit" disabled={invite.isPending}>{invite.isPending ? 'Sending...' : 'Send invitation'}<ArrowRight size={15}/></button></div><p className="helper-text">The invitation link is delivered by email and expires after 48 hours.</p></form>}{members.isError && <FormAlert message={getMessage(members.error)}/>}<div className="table-card"><div className="table-toolbar"><div><h2>Hospital members</h2><span>{members.data?.length ?? 0} accounts</span></div><div className="table-search"><Search size={15}/><input aria-label="Search members" placeholder="Search members" onChange={(e) => document.querySelectorAll<HTMLTableRowElement>('[data-member-email]').forEach((row) => { row.hidden = !row.dataset.memberEmail?.includes(e.target.value.toLowerCase()); })}/></div></div>{members.isPending ? <LoadingRows/> : members.data?.length ? <div className="table-scroll"><table><thead><tr><th>MEMBER</th><th>ROLE</th><th>ACCOUNT</th><th>MEMBERSHIP</th>{canManage && <th/>}</tr></thead><tbody>{members.data.map((person) => <tr key={person.user_id} data-member-email={person.email.toLowerCase()}><td><div className="member-cell"><span className="avatar table-avatar">{person.email.slice(0,1).toUpperCase()}</span><span><strong>{person.email}</strong><small>{person.account_status === 'active' ? 'Verified account' : person.account_status}</small></span></div></td><td>{person.roles.map((role) => <span className="role-tag" key={role}>{role.replaceAll('_',' ')}</span>)}</td><td><span className={`status-pill ${person.account_status === 'active' ? 'good' : 'neutral'}`}>{person.account_status}</span></td><td><span className={`status-pill ${person.membership_status === 'active' ? 'good' : 'neutral'}`}>{person.membership_status}</span></td>{canManage && <td><button className="text-button table-action" onClick={() => changeStatus.mutate({ userId: person.user_id, status: person.membership_status === 'active' ? 'suspended' : 'active' })} disabled={changeStatus.isPending}>{person.membership_status === 'active' ? 'Suspend' : 'Activate'}</button></td>}</tr>)}</tbody></table></div> : <div className="table-empty"><Users size={25}/><strong>No members found</strong><span>Members of this hospital will appear here.</span></div>}</div>{canManage && <div className="table-card invite-list"><div className="table-toolbar"><div><h2>Invitations</h2><span>Invitations sent to your hospital</span></div></div>{invitations.isError && <FormAlert message={getMessage(invitations.error)}/>}{invitations.isPending ? <LoadingRows/> : invitations.data?.length ? <div className="table-scroll"><table><thead><tr><th>EMAIL</th><th>ROLE</th><th>EXPIRES</th><th>STATUS</th>{canInvite && <th/>}</tr></thead><tbody>{invitations.data.map((inv) => <tr key={inv.id}><td><strong>{inv.email}</strong></td><td>{inv.role.replaceAll('_',' ')}</td><td>{new Date(inv.expires_at).toLocaleDateString()}</td><td><span className={`status-pill ${inv.accepted ? 'good' : inv.revoked ? 'neutral' : 'planned'}`}>{inv.accepted ? 'Accepted' : inv.revoked ? 'Revoked' : 'Pending'}</span></td>{canInvite && <td>{!inv.accepted && !inv.revoked && <button className="text-button table-action" onClick={() => revokeInvite.mutate(inv.id)} disabled={revokeInvite.isPending}>Revoke</button>}</td>}</tr>)}</tbody></table></div> : <div className="small-empty">No invitations to show.</div>}</div>}</>;
}

function LoadingRows() { return <div className="loading-rows" aria-label="Loading"><span/><span/><span/><span/></div>; }

function HospitalSettings() {
  const hospitalId = useWorkspace((state) => state.hospitalId);
  const account = useQuery({ queryKey: q.account, queryFn: () => api<Account>('/auth/me') }).data;
  const canRead = account?.memberships.some((membership) => membership.hospital_id === hospitalId && membership.permissions.includes('hospital.read')) ?? false;
  const hospital = useQuery({ queryKey: [...q.currentHospital, hospitalId], queryFn: () => api<HospitalRecord>('/hospitals/current', {}, hospitalId ?? undefined), enabled: Boolean(hospitalId && canRead) });
  if (!canRead) return <Unavailable title="Hospital settings" subtitle="View your current hospital workspace information" icon={Hospital} reason="Your current membership does not include permission to view hospital settings."/>;
  return <><PageHeading eyebrow="ADMINISTRATION" title="Hospital settings" subtitle="View your current hospital workspace information."/><div className="settings-card"><div className="settings-heading"><span className="feature-icon teal"><Building2 size={19}/></span><div><h2>Hospital profile</h2><p>Your selected workspace</p></div><span className="status-pill good">Connected</span></div>{hospital.isError ? <FormAlert message={getMessage(hospital.error)}/> : hospital.isPending ? <LoadingRows/> : <dl className="detail-list"><div><dt>Hospital name</dt><dd>{hospital.data.name}</dd></div><div><dt>Workspace status</dt><dd><span className="status-pill good">{hospital.data.status}</span></dd></div><div><dt>Hospital ID</dt><dd className="mono">{hospital.data.id}</dd></div></dl>}<p className="helper-text">Hospital configuration controls will be available when the settings API is implemented.</p></div></>;
}

function ProfilePage({ account }: { account: Account }) {
  const client = useQueryClient();
  const sessions = useQuery({ queryKey: q.sessions, queryFn: () => api<Session[]>('/auth/sessions') });
  const revoke = useMutation({ mutationFn: (id: string) => api(`/auth/sessions/${id}`, { method: 'DELETE' }), onSuccess: async () => { await client.invalidateQueries({ queryKey: q.sessions }); } });
  const logoutAll = useMutation({ mutationFn: () => api('/auth/logout-all', { method: 'POST' }), onSuccess: async () => { await client.clear(); window.location.assign('/login'); } });
  const current = account.memberships.find((m) => m.hospital_id === useWorkspace.getState().hospitalId);
  return <><PageHeading eyebrow="ACCOUNT" title="Profile & security" subtitle="Review your account, hospital memberships, and active sessions."/><div className="profile-layout"><section className="settings-card"><div className="settings-heading"><span className="avatar profile-large">{account.email.slice(0,1).toUpperCase()}</span><div><h2>Account details</h2><p>Authenticated hospital account</p></div></div><dl className="detail-list"><div><dt>Email address</dt><dd>{account.email}</dd></div><div><dt>Account status</dt><dd><span className="status-pill good">{account.status}</span></dd></div><div><dt>Selected hospital</dt><dd>{current?.hospital_name ?? 'No hospital selected'}</dd></div><div><dt>Memberships</dt><dd>{account.memberships.length}</dd></div></dl></section><section className="settings-card session-card"><div className="settings-heading"><span className="feature-icon violet"><ShieldCheck size={19}/></span><div><h2>Active sessions</h2><p>Revoke access from a device you no longer use.</p></div><button className="button danger-outline" onClick={() => logoutAll.mutate()} disabled={logoutAll.isPending}>{logoutAll.isPending ? 'Signing out...' : 'Sign out all'}</button></div>{sessions.isError && <FormAlert message={getMessage(sessions.error)}/>}{sessions.isPending ? <LoadingRows/> : sessions.data?.length ? <ul className="session-list">{sessions.data.map((session) => <li key={session.id}><div className="session-symbol"><MoreHorizontal size={19}/></div><div className="session-info"><strong>{session.user_agent || 'Unknown device'}</strong><span>{session.current ? 'This session' : `Last active ${new Date(session.last_seen_at).toLocaleString()}`}</span></div>{session.current ? <span className="status-pill good">Current</span> : <button className="text-button" onClick={() => revoke.mutate(session.id)} disabled={revoke.isPending}>Revoke</button>}</li>)}</ul> : <div className="small-empty">No sessions available.</div>}</section></div></>;
}

function PlatformHospitals() {
  const client = useQueryClient(); const hospitals = useQuery({ queryKey: q.hospitals, queryFn: () => api<HospitalRecord[]>('/platform/hospitals') });
  const [createOpen, setCreateOpen] = useState(false); const [name, setName] = useState(''); const [email, setEmail] = useState(''); const [error, setError] = useState('');
  const create = useMutation({ mutationFn: () => api('/platform/hospitals', { method: 'POST', body: JSON.stringify({ name, admin_email: email }) }), onSuccess: async () => { setName(''); setEmail(''); setCreateOpen(false); await client.invalidateQueries({ queryKey: q.hospitals }); }, onError: (e) => setError(getMessage(e)) });
  const toggle = useMutation({ mutationFn: ({ id, status }: { id: string; status: string }) => api(`/platform/hospitals/${id}`, { method: 'PATCH', body: JSON.stringify({ status }) }), onSuccess: () => client.invalidateQueries({ queryKey: q.hospitals }) });
  if (hospitals.isError && (hospitals.error instanceof ApiError && [401,403].includes(hospitals.error.status))) return <Unavailable title="Platform hospitals" subtitle="Platform-wide hospital operations" icon={Building2} reason="This platform operation requires an authorized platform administrator account."/>;
  return <><PageHeading eyebrow="PLATFORM OPERATIONS" title="Hospitals" subtitle="Create and manage hospital workspaces." action={<button className="button primary" onClick={() => setCreateOpen(!createOpen)}><Plus size={16}/>Add hospital</button>}/>{createOpen && <form className="invite-panel" onSubmit={(e) => { e.preventDefault(); setError(''); if (name.trim().length < 2 || !emailSchema.safeParse(email).success) { setError('Enter a hospital name and valid administrator email.'); return; } create.mutate(); }}><div className="invite-panel-title"><div><span className="eyebrow">NEW WORKSPACE</span><h2>Create a hospital</h2></div><button type="button" className="icon-button" onClick={() => setCreateOpen(false)} aria-label="Close"><X size={17}/></button></div><FormAlert message={error}/><div className="invite-fields"><Field label="Hospital name" value={name} onChange={(e) => setName(e.target.value)} placeholder="Northside Medical Center"/><Field label="First administrator email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="admin@hospital.org"/><button className="button primary invite-submit" disabled={create.isPending}>{create.isPending ? 'Creating...' : 'Create workspace'}<ArrowRight size={15}/></button></div><p className="helper-text">A secure administrator invitation will be sent by email.</p></form>}{hospitals.isError && <FormAlert message={getMessage(hospitals.error)}/>}<div className="table-card"><div className="table-toolbar"><div><h2>Hospital workspaces</h2><span>{hospitals.data?.length ?? 0} organizations</span></div></div>{hospitals.isPending ? <LoadingRows/> : hospitals.data?.length ? <div className="table-scroll"><table><thead><tr><th>HOSPITAL</th><th>STATUS</th><th>WORKSPACE ID</th><th/></tr></thead><tbody>{hospitals.data.map((hospital) => <tr key={hospital.id}><td><div className="member-cell"><span className="feature-icon teal"><Hospital size={17}/></span><strong>{hospital.name}</strong></div></td><td><span className={`status-pill ${hospital.status === 'active' ? 'good' : 'neutral'}`}>{hospital.status}</span></td><td className="mono">{hospital.id.slice(0,8)}...</td><td><button className="text-button table-action" onClick={() => toggle.mutate({ id: hospital.id, status: hospital.status === 'active' ? 'suspended' : 'active' })} disabled={toggle.isPending}>{hospital.status === 'active' ? 'Suspend' : 'Reactivate'}</button></td></tr>)}</tbody></table></div> : <div className="table-empty"><Building2 size={25}/><strong>No hospitals yet</strong><span>Create the first hospital workspace to get started.</span></div>}</div></>;
}

export default function App() {
  return <Routes>
    <Route path="/login" element={<LoginPage/>}/>
    <Route path="/forgot-password" element={<ForgotPage/>}/>
    <Route path="/accept-invitation" element={<SetPasswordPage kind="invite"/>}/>
    <Route path="/reset-password" element={<SetPasswordPage kind="reset"/>}/>
    <Route path="/app" element={<RequireAuth/>}>
      <Route index element={<AccountDashboard/>}/>
      <Route path="chat" element={<MedicalChatRoute/>}/>
      <Route path="feedback" element={<FeedbackRoute/>}/>
      <Route path="history" element={<MedicalChatRoute/>}/>
      <Route path="knowledge" element={<Navigate to="/app/documents" replace/>}/>
      <Route path="documents" element={<AccountDocuments/>}/>
      <Route path="users" element={<UsersPage/>}/>
      <Route path="settings/hospital" element={<HospitalSettings/>}/>
      <Route path="analytics" element={<OperationsRoute/>}/>
      <Route path="evaluation" element={<Unavailable title="Feedback & evaluation" subtitle="Review answer quality and evaluation runs" icon={ShieldCheck} reason="Evaluation services arrive in a later backend stage. No evaluation data has been requested."/>}/>
      <Route path="platform" element={<PlatformHospitals/>}/>
      <Route path="profile" element={<AccountProfile/>}/>
    </Route>
    <Route path="*" element={<Navigate to="/app" replace/>}/>
  </Routes>;
}

