import { useEffect, useRef, useState } from 'react'
import { api, message, setUnauthorizedHandler } from './lib/api'

type Job = { company_name:string; job_title:string; job_id:string; job_url:string; recruiter_name:string; recruiter_email:string; required_experience:string; required_skills:string[]; job_description:string; application_instructions:string; additional_contact_details:string; missing_information:string[] }
type Draft = { kind:'email'|'referral'; recipient:string; subject:string; body:string; company:string; job_title:string; match_summary:string; idempotency_key:string; attach_resume:boolean; sent:boolean }
type Gmail = { connected:boolean; email:string; error:string }
type History = { id:string; recipient:string; company:string; job_title:string; subject:string; body:string; status:string; error_message:string; created_at:string }
type Notice = { text:string; kind:'success'|'error'|'info' }

// Editable profile fields. Keep in sync with backend/app/schemas.py (ProfileInput).
const PROFILE_FIELDS = [
  { key:'full_name', label:'Full name' },
  { key:'contact_email', label:'Email' },
  { key:'phone', label:'Phone' },
  { key:'location', label:'Location' },
  { key:'current_job_title', label:'Current job title' },
  { key:'current_company', label:'Current company' },
  { key:'years_experience', label:'Total years of experience' },
  { key:'linkedin_url', label:'LinkedIn URL' },
  { key:'github_url', label:'GitHub URL' },
  { key:'portfolio_url', label:'Portfolio URL' },
  { key:'professional_summary', label:'Professional summary', long:true },
  { key:'technical_skills', label:'Skills (languages, frameworks, databases, tools)', long:true },
  { key:'work_experience', label:'Work experience', long:true },
  { key:'education', label:'Education', long:true },
  { key:'certifications', label:'Certifications', long:true },
  { key:'projects', label:'Projects', long:true },
] as const
type FieldKey = typeof PROFILE_FIELDS[number]['key']
type Profile = Record<FieldKey, string> & { resume_filename:string; has_resume_text:boolean }
const blankProfile = { ...Object.fromEntries(PROFILE_FIELDS.map(f => [f.key, ''])), resume_filename:'', has_resume_text:false } as Profile
const fieldLabel = (key:string) => PROFILE_FIELDS.find(f => f.key === key)?.label ?? key
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`)

type User = { id:string; email:string; name:string; picture:string }

// Signs the user in with Google; shows the app only for a signed-in user.
function App() {
  const [user, setUser] = useState<User|null|undefined>(undefined) // undefined = checking
  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null)) // session expired -> back to sign-in
    api.get('/auth/me').then(r => setUser(r.data)).catch(() => setUser(null))
  }, [])
  const signOut = async () => { try { await api.post('/auth/logout') } finally { setUser(null) } }
  if (user === undefined) return <div className="grid min-h-screen place-items-center text-slate-500">Loading…</div>
  if (!user) return <Login onSignedIn={setUser}/>
  return <Workspace key={user.id} user={user} signOut={signOut}/>
}

declare global { interface Window { google?: any } }

function Login({onSignedIn}:{onSignedIn:(u:User)=>void}) {
  const button = useRef<HTMLDivElement>(null)
  const [error, setError] = useState(''), [busy, setBusy] = useState(false)
  useEffect(() => {
    let cancelled = false
    const start = async () => {
      try {
        const { data } = await api.get('/auth/config')
        if (!data.google_client_id) { setError('Google login is not configured on the server (GOOGLE_CLIENT_ID).'); return }
        await loadGoogleScript()
        if (cancelled || !button.current) return
        window.google.accounts.id.initialize({
          client_id: data.google_client_id,
          callback: async (resp:{credential:string}) => {
            setBusy(true); setError('')
            try { const r = await api.post('/auth/google', {credential: resp.credential}); onSignedIn(r.data) }
            catch(e) { setError(message(e)) } finally { setBusy(false) }
          },
        })
        window.google.accounts.id.renderButton(button.current, { theme:'outline', size:'large', text:'signin_with', shape:'pill' })
      } catch(e) { setError(message(e)) }
    }
    start()
    return () => { cancelled = true }
  }, [])
  return <div className="grid min-h-screen place-items-center bg-slate-50 p-5"><div className="card w-full max-w-sm p-8 text-center"><div className="mb-2 text-2xl font-bold">Outreach<span className="text-indigo-600">AI</span></div><p className="mb-6 text-sm text-slate-500">Sign in to see your own profile, CV, and email history.</p><div className="flex justify-center" ref={button}/>{busy&&<p className="mt-4 text-sm text-slate-500">Signing in…</p>}{error&&<p className="mt-4 text-sm text-red-600">{error}</p>}</div></div>
}

let googleScript: Promise<void> | null = null
const loadGoogleScript = () => googleScript ??= new Promise<void>((resolve, reject) => {
  const s = document.createElement('script')
  s.src = 'https://accounts.google.com/gsi/client'; s.async = true
  s.onload = () => resolve(); s.onerror = () => { googleScript = null; reject(new Error('Could not load Google sign-in. Check your internet connection.')) }
  document.head.appendChild(s)
})

function Workspace({user, signOut}:{user:User; signOut:()=>void}) {
  const [tab, setTab] = useState<'dashboard'|'profile'|'history'>('dashboard')
  const [profile, setProfile] = useState<Profile>(blankProfile), [job, setJob] = useState<Job|null>(null), [draft, setDraft] = useState<Draft|null>(null)
  const [post, setPost] = useState(''), [jobUrl, setJobUrl] = useState(''), [loading, setLoading] = useState(''), [notice, setNotice] = useState<Notice|null>(null)
  const [gmail, setGmail] = useState<Gmail>({connected:false,email:'',error:''}), [history,setHistory] = useState<History[]>([])
  const [uploadPct, setUploadPct] = useState(0), [suggestions, setSuggestions] = useState<Record<string,string>>({})
  const cvInput = useRef<HTMLInputElement>(null), noticeTimer = useRef<number>()
  const alert = (text:string, kind:Notice['kind']='info') => {
    setNotice({text, kind}); window.clearTimeout(noticeTimer.current)
    noticeTimer.current = window.setTimeout(() => setNotice(null), kind === 'error' ? 15000 : 7000)
  }
  const fail = (e:unknown) => alert(message(e), 'error')

  const load = async () => {
    try {
      const [p,g,h] = await Promise.all([api.get('/profile'),api.get('/gmail/status'),api.get('/emails/history')])
      setProfile(p.data); setGmail(g.data); setHistory(h.data)
    } catch { alert('Could not reach the backend at http://localhost:8001. Start it with: cd backend && .venv/bin/uvicorn app.main:app --reload --port 8001', 'error') }
  }
  useEffect(() => {
    load()
    // Google redirects back here after the OAuth callback.
    const params = new URLSearchParams(location.search), result = params.get('gmail')
    if (result === 'connected') alert('Gmail connected successfully.', 'success')
    if (result === 'error') alert(`Gmail connection failed: ${params.get('message') || 'unknown error'}`, 'error')
    if (result) history_replace()
  }, [])

  const analyze = async () => { setLoading('analyze'); try { const r=await api.post('/jobs/analyze',{post_text:post.trim(),url:jobUrl.trim()}); setJob(r.data); setDraft(null); alert(`Job details extracted.${r.data.job_id?'':' No job ID was found — add it manually if you have one.'}${r.data.recruiter_email?'':' No recruiter email was found.'}`, 'success') } catch(e) { fail(e) } finally { setLoading('') } }
  const generate = async () => { if (!job) return; setLoading('generate'); try { const r=await api.post('/jobs/generate-email',{job,recipient:job.recruiter_email}); setDraft({...r.data, kind:'email', idempotency_key:newKey(), attach_resume:!!profile.resume_filename, sent:false}); alert('Your email draft is ready to review. Nothing has been sent.', 'success') } catch(e) { fail(e) } finally { setLoading('') } }
  const generateReferral = async (referrer_name:string, recipient:string) => { if (!job) return; setLoading('referral'); try { const r=await api.post('/jobs/generate-referral',{job,referrer_name,recipient}); setDraft({...r.data, kind:'referral', idempotency_key:newKey(), attach_resume:!!profile.resume_filename, sent:false}); alert('Your referral request is ready to review. Copy it (e.g. for LinkedIn) or send it by email.', 'success') } catch(e) { fail(e) } finally { setLoading('') } }
  const send = async () => {
    if (!draft || draft.sent || !confirm(`Send this email to ${draft.recipient} from ${gmail.email}?`)) return
    setLoading('send')
    try {
      // The idempotency key is fixed per draft, so a double click or retry cannot send twice.
      const r = await api.post('/emails/send',{recipient:draft.recipient,subject:draft.subject,body:draft.body,company:draft.company,job_title:draft.job_title,attach_resume:draft.attach_resume,idempotency_key:draft.idempotency_key})
      setDraft({...draft, sent:true}); alert(`Gmail confirmed the email was sent (message id ${r.data.gmail_message_id}).`, 'success'); load()
    } catch(e) { fail(e); load() } finally { setLoading('') }
  }
  const connect = async () => { setLoading('gmail'); try { const r=await api.get('/gmail/auth'); location.href=r.data.authorization_url } catch(e) { fail(e); setLoading('') } }
  const disconnect = async () => { if (!confirm('Disconnect Gmail? The stored token will be deleted and revoked.')) return; try { await api.post('/gmail/disconnect'); alert('Gmail disconnected.', 'success'); load() } catch(e) { fail(e) } }
  const saveProfile = async () => { setLoading('profile'); try { const r=await api.put('/profile', profile); setProfile(r.data); alert('Profile saved.', 'success') } catch(e) { fail(e) } finally { setLoading('') } }
  const upload = async (file?:File) => {
    if (!file) return
    if (!file.name.toLowerCase().endsWith('.pdf')) { alert('Please choose a PDF file.', 'error'); return }
    if (file.size > 10*1024*1024) { alert('The PDF is larger than 10 MB.', 'error'); return }
    const form=new FormData(); form.append('file',file); setLoading('upload'); setUploadPct(0); setTab('profile')
    try {
      const r=await api.post('/profile/upload-resume',form,{timeout:240000,onUploadProgress:ev=>setUploadPct(ev.total?Math.round(ev.loaded*100/ev.total):0)})
      setProfile(r.data.profile); setSuggestions(r.data.suggestions || {})
      alert(r.data.message, r.data.ai_status === 'ok' ? 'success' : 'error')
    } catch(e) { fail(e) } finally { setLoading(''); setUploadPct(0); if(cvInput.current) cvInput.current.value='' }
  }
  const applySuggestions = async (keys:string[]) => {
    const updated = {...profile}; keys.forEach(k => { (updated as Record<string,unknown>)[k] = suggestions[k] })
    setLoading('profile')
    try { const r=await api.put('/profile', updated); setProfile(r.data); const rest={...suggestions}; keys.forEach(k=>delete rest[k]); setSuggestions(rest); alert('Resume values applied and saved.', 'success') } catch(e) { fail(e) } finally { setLoading('') }
  }
  const dismissSuggestion = (key:string) => { const rest={...suggestions}; delete rest[key]; setSuggestions(rest) }

  const noticeColor = notice?.kind==='error' ? 'bg-red-700' : notice?.kind==='success' ? 'bg-emerald-700' : 'bg-slate-900'
  return <div className="min-h-screen md:flex">
    <aside className="w-full bg-slate-950 p-5 text-white md:min-h-screen md:w-64"><div className="mb-10 text-xl font-bold">Outreach<span className="text-indigo-400">AI</span></div><nav className="flex gap-2 md:block">{[['dashboard','Dashboard'],['profile','My Profile'],['history','Email History']].map(([id,label])=><button key={id} onClick={()=>setTab(id as typeof tab)} className={`mb-1 rounded-lg px-3 py-2 text-left text-sm md:block md:w-full ${tab===id?'bg-indigo-600':'text-slate-300 hover:bg-slate-800'}`}>{label}</button>)}</nav>
      <div className="mt-8 flex items-center gap-3 rounded-xl bg-slate-900 p-3 text-xs">{user.picture?<img src={user.picture} alt="" referrerPolicy="no-referrer" className="h-8 w-8 rounded-full"/>:<div className="grid h-8 w-8 place-items-center rounded-full bg-indigo-600 font-bold">{(user.name||user.email)[0]?.toUpperCase()}</div>}<div className="min-w-0 flex-1"><p className="truncate text-slate-200">{user.name||user.email}</p><p className="truncate text-slate-400" title={user.email}>{user.email}</p><button className="mt-1 text-indigo-300 hover:text-white" onClick={signOut}>Sign out</button></div></div>
      <div className="mt-4 rounded-xl bg-slate-900 p-3 text-xs"><p className="mb-2 text-slate-400">Gmail</p><p className={gmail.connected?'text-emerald-400':'text-amber-300'}>{gmail.connected ? `Connected: ${gmail.email}` : 'Not connected'}</p>{gmail.error&&<p className="mt-1 text-red-300">{gmail.error}</p>}<button className="mt-3 text-indigo-300 hover:text-white disabled:opacity-50" disabled={loading==='gmail'} onClick={gmail.connected ? disconnect : connect}>{gmail.connected?'Disconnect':loading==='gmail'?'Opening Google…':'Connect Gmail'}</button></div>
      <div className="mt-4 rounded-xl bg-slate-900 p-3 text-xs"><p className="mb-2 text-slate-400">Current CV</p>{profile.resume_filename ? <><p className="truncate text-slate-200" title={profile.resume_filename}>📄 {profile.resume_filename}</p><a className="mt-3 inline-block text-indigo-300 hover:text-white" href={`${api.defaults.baseURL}/profile/resume`} target="_blank" rel="noopener noreferrer">View CV</a></> : <><p className="text-amber-300">No CV uploaded</p><button className="mt-3 text-indigo-300 hover:text-white" onClick={()=>cvInput.current?.click()}>Upload CV</button></>}</div></aside>
    <main className="mx-auto w-full max-w-6xl p-5 md:p-9"><div className="mb-6 flex items-center justify-end gap-3">{loading==='upload'&&<span className="text-sm text-slate-500">{uploadPct<100?`Uploading ${uploadPct}%`:'Reading CV with AI… this can take up to a minute'}</span>}<input ref={cvInput} className="hidden" type="file" accept="application/pdf,.pdf" onChange={e=>upload(e.target.files?.[0])}/><button className="btn-secondary" disabled={loading==='upload'} onClick={()=>cvInput.current?.click()}>{loading==='upload'?'Reading CV…':profile.resume_filename?'Replace CV':'Upload CV'}</button></div>
      {notice&&<div role="status" className={`mb-5 flex items-start justify-between gap-4 rounded-lg px-4 py-3 text-sm text-white ${noticeColor}`}><span>{notice.text}</span><button className="opacity-70 hover:opacity-100" onClick={()=>setNotice(null)}>✕</button></div>}
      {tab==='dashboard' && <Dashboard post={post} setPost={setPost} jobUrl={jobUrl} setJobUrl={setJobUrl} generateReferral={generateReferral} job={job} setJob={setJob} draft={draft} setDraft={setDraft} profile={profile} gmail={gmail} loading={loading} analyze={analyze} generate={generate} send={send} copied={()=>alert('Email copied to clipboard.','success')} notify={alert}/>}
      {tab==='profile' && <ProfileView profile={profile} setProfile={setProfile} loading={loading} save={saveProfile} upload={upload} suggestions={suggestions} apply={applySuggestions} dismiss={dismissSuggestion}/>}
      {tab==='history' && <HistoryView items={history} refresh={load}/>}
    </main></div>
}
const history_replace = () => window.history.replaceState({}, '', window.location.pathname)

function Dashboard(p:{post:string;setPost:(v:string)=>void;jobUrl:string;setJobUrl:(v:string)=>void;generateReferral:(name:string,recipient:string)=>void;job:Job|null;setJob:(j:Job)=>void;draft:Draft|null;setDraft:(d:Draft)=>void;profile:Profile;gmail:Gmail;loading:string;analyze:()=>void;generate:()=>void;send:()=>void;copied:()=>void;notify:(text:string,kind?:Notice['kind'])=>void}) {
  const {job, draft} = p
  const [preview, setPreview] = useState(false)
  const [instruction, setInstruction] = useState(''), [refining, setRefining] = useState(false)
  const [undo, setUndo] = useState<{subject:string;body:string}[]>([])
  const [referrerName, setReferrerName] = useState(''), [referrerEmail, setReferrerEmail] = useState('')
  const validUrl = /^https?:\/\/\S+\.\S+/.test(p.jobUrl.trim())
  useEffect(() => { setPreview(false); setUndo([]); setInstruction('') }, [draft?.idempotency_key])
  // Ask Gemini to rewrite the current draft (your manual edits included). Nothing is sent.
  const refine = async (text:string) => {
    if (!draft || !text.trim() || refining) return
    setRefining(true)
    try {
      const r = await api.post('/jobs/refine-email', {subject:draft.subject, body:draft.body, instruction:text.trim(), job})
      setUndo([...undo, {subject:draft.subject, body:draft.body}].slice(-10))
      p.setDraft({...draft, subject:r.data.subject, body:r.data.body}); setInstruction('')
      p.notify('Email updated by AI. Review it before sending.', 'success')
    } catch(e) { p.notify(message(e), 'error') } finally { setRefining(false) }
  }
  const undoRefine = () => { const last = undo[undo.length-1]; if (!last || !draft) return; p.setDraft({...draft, ...last}); setUndo(undo.slice(0,-1)) }
  const edit = (patch:Partial<Draft>) => p.setDraft({...draft!, ...patch})
  const validRecipient = !!draft && /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(draft.recipient)
  const canSend = !!draft && !draft.sent && validRecipient && !!draft.subject.trim() && !!draft.body.trim() && p.gmail.connected
  return <><header className="mb-7"><p className="text-sm font-semibold text-indigo-600">PERSONAL JOB OUTREACH</p><h1 className="text-3xl font-bold">Turn a hiring post into a thoughtful email.</h1><p className="mt-2 text-slate-500">Nothing sends until you review, preview, and explicitly confirm it.</p></header>
    {!p.profile.full_name&&<p className="mb-5 rounded-lg bg-amber-50 p-3 text-sm text-amber-800">Your profile is empty. Upload your CV or fill in <b>My Profile</b> first — the AI only uses facts from your profile.</p>}
    <div className="grid gap-6 lg:grid-cols-2"><section className="card p-5"><label className="label">Job link</label><input className="field" type="url" placeholder="https://company.com/careers/job/12345" value={p.jobUrl} onChange={e=>p.setJobUrl(e.target.value)}/>{p.jobUrl.trim()&&!validUrl&&<p className="mt-1 text-xs text-red-600">Enter a full link starting with https://</p>}<p className="my-3 text-center text-xs font-semibold uppercase text-slate-400">and / or</p><label className="label">Job description or hiring post</label><textarea className="field min-h-48" placeholder="Paste the job description or hiring post text here…" value={p.post} onChange={e=>p.setPost(e.target.value)}/><p className="mt-1 text-xs text-slate-400">Most career sites can be read from the link. LinkedIn and some sites block automatic access — then paste the text as well.</p><button className="btn-primary mt-4" disabled={p.loading==='analyze'||(!validUrl&&p.post.trim().length<20)} onClick={p.analyze}>{p.loading==='analyze'?'Analyzing…':'Analyze post'}</button></section>
      <section className="card p-5"><h2 className="mb-4 font-bold">Extracted job details</h2>{!job?<p className="text-sm text-slate-500">Job details will appear here after analysis.</p>:<div className="space-y-3 text-sm"><Row label="Company" value={job.company_name}/><Row label="Job title" value={job.job_title}/><label className="label">Job ID</label><input className="field" value={job.job_id} placeholder="Not found — enter it if you have it" onChange={e=>p.setJob({...job,job_id:e.target.value})}/>{job.job_url&&<div><span className="text-slate-500">Link: </span><a className="break-all text-indigo-600 hover:underline" href={job.job_url} target="_blank" rel="noopener noreferrer">{job.job_url}</a></div>}<Row label="Recruiter" value={job.recruiter_name}/><label className="label">Recruiter email</label><input className="field" value={job.recruiter_email} placeholder="Enter the recipient email" onChange={e=>p.setJob({...job,recruiter_email:e.target.value})}/><Row label="Experience" value={job.required_experience}/><Row label="Skills" value={job.required_skills.join(', ')}/>{job.missing_information.length>0&&<p className="rounded bg-amber-50 p-2 text-amber-800">Missing: {job.missing_information.join(', ')}</p>}<button className="btn-primary" onClick={p.generate} disabled={p.loading==='generate'||!p.profile.full_name}>{p.loading==='generate'?'Writing…':draft?.kind==='email'?'Regenerate email':'Generate recruiter email'}</button>
        <div className="mt-2 rounded-xl border border-slate-200 p-3"><p className="font-semibold">Ask an employee for a referral</p><p className="mb-2 text-xs text-slate-500">Short, formal message that mentions the job ID, the link, and your attached CV.</p><div className="grid gap-2 sm:grid-cols-2"><input className="field" placeholder="Employee's name (optional)" value={referrerName} onChange={e=>setReferrerName(e.target.value)}/><input className="field" placeholder="Employee's email (optional)" value={referrerEmail} onChange={e=>setReferrerEmail(e.target.value)}/></div><button className="btn-primary mt-3" onClick={()=>p.generateReferral(referrerName,referrerEmail)} disabled={p.loading==='referral'||!p.profile.full_name}>{p.loading==='referral'?'Writing…':draft?.kind==='referral'?'Regenerate referral request':'Generate referral request'}</button></div></div>}</section></div>
    {draft&&<section className="card mt-6 p-5"><div className="mb-4 flex flex-wrap items-center justify-between gap-2"><div><h2 className="font-bold">{preview?'Preview':draft.kind==='referral'?'Review & edit your referral request':'Review & edit your email'}</h2><p className="text-sm text-slate-500">{draft.match_summary}</p></div>{draft.sent&&<span className="rounded-full bg-emerald-50 px-3 py-1 text-xs text-emerald-700">Sent</span>}</div>
      {!preview ? <div className="grid gap-3"><label><span className="label">To</span><input className="field" value={draft.recipient} placeholder={draft.kind==='referral'?"Employee's email — or leave empty and copy the message":'recruiter@company.com'} disabled={draft.sent} onChange={e=>edit({recipient:e.target.value})}/></label>{draft.recipient&&!validRecipient&&<p className="text-xs text-red-600">Enter a valid email address.</p>}<label><span className="label">Subject</span><input className="field" value={draft.subject} disabled={draft.sent} onChange={e=>edit({subject:e.target.value})}/></label><label><span className="label">Body</span><textarea className="field min-h-64" value={draft.body} disabled={draft.sent} onChange={e=>edit({body:e.target.value})}/></label><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={draft.attach_resume} disabled={!p.profile.resume_filename||draft.sent} onChange={e=>edit({attach_resume:e.target.checked})}/>{p.profile.resume_filename?`Attach resume (${p.profile.resume_filename})`:'No resume uploaded to attach'}</label>
        {!draft.sent&&<div className="rounded-xl border border-indigo-100 bg-indigo-50/50 p-3"><p className="label">Edit with AI</p><div className="mb-2 flex flex-wrap gap-2">{QUICK_EDITS.map(q=><button key={q} className="rounded-full border border-indigo-200 bg-white px-3 py-1 text-xs text-indigo-700 hover:bg-indigo-50 disabled:opacity-50" disabled={refining} onClick={()=>refine(q)}>{q}</button>)}</div><div className="flex gap-2"><input className="field" value={instruction} maxLength={500} disabled={refining} placeholder="e.g. Make it shorter and mention I can join immediately" onChange={e=>setInstruction(e.target.value)} onKeyDown={e=>{ if (e.key==='Enter') refine(instruction) }}/><button className="btn-primary whitespace-nowrap" disabled={refining||instruction.trim().length<2} onClick={()=>refine(instruction)}>{refining?'Rewriting…':'Apply'}</button>{undo.length>0&&<button className="btn-secondary" disabled={refining} onClick={undoRefine}>Undo</button>}</div><p className="mt-1 text-xs text-slate-500">The AI only rewrites. It won't add skills or experience that aren't in the draft or your profile.</p></div>}</div>
      : <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm"><p><span className="text-slate-500">From: </span>{p.gmail.email||'(connect Gmail)'}</p><p><span className="text-slate-500">To: </span>{draft.recipient||'—'}</p><p><span className="text-slate-500">Subject: </span><b>{draft.subject}</b></p>{draft.attach_resume&&p.profile.resume_filename&&<p><span className="text-slate-500">Attachment: </span>📎 {p.profile.resume_filename}</p>}<hr className="my-3"/><div className="whitespace-pre-wrap leading-relaxed">{draft.body}</div></div>}
      {!p.gmail.connected&&!draft.sent&&<p className="mt-3 text-sm text-amber-700">Connect Gmail (left sidebar) to send this email.</p>}
      <div className="mt-4 flex flex-wrap gap-3"><button className="btn-secondary" onClick={()=>setPreview(!preview)}>{preview?'Back to editing':'Preview'}</button><button className="btn-secondary" onClick={()=>navigator.clipboard.writeText(draft.body).then(p.copied)}>Copy message only</button><button className="btn-secondary" onClick={()=>navigator.clipboard.writeText(`To: ${draft.recipient}\nSubject: ${draft.subject}\n\n${draft.body}`).then(p.copied)}>Copy email</button><button className="btn-primary" onClick={p.send} disabled={p.loading==='send'||!canSend}>{draft.sent?'Sent ✓':p.loading==='send'?'Sending…':'Send email'}</button></div></section>}</>
}
const QUICK_EDITS = ['Make it shorter', 'More formal', 'More friendly', 'More confident', 'Fix grammar', 'Improve the subject line']
const Row=({label,value}:{label:string,value:string})=><div><span className="text-slate-500">{label}: </span><span>{value||'Not provided'}</span></div>

function ProfileView({profile,setProfile,loading,save,upload,suggestions,apply,dismiss}:{profile:Profile;setProfile:(p:Profile)=>void;loading:string;save:()=>void;upload:(f?:File)=>void;suggestions:Record<string,string>;apply:(keys:string[])=>void;dismiss:(k:string)=>void}) {
  const pending = Object.keys(suggestions)
  return <><header className="mb-7"><h1 className="text-3xl font-bold">My professional profile</h1><p className="mt-2 text-slate-500">These facts are the only facts the AI may use in your email. Uploading a CV fills empty fields; review everything and click Save.</p></header>
    {pending.length>0&&<div className="card mb-6 border-indigo-200 p-5"><div className="mb-3 flex flex-wrap items-center justify-between gap-2"><div><h2 className="font-bold">Review values from your CV</h2><p className="text-sm text-slate-500">These fields already had a value, so the CV value was not applied automatically.</p></div><button className="btn-primary" disabled={loading==='profile'} onClick={()=>apply(pending)}>Use all CV values</button></div>
      <div className="space-y-3">{pending.map(k=><div key={k} className="rounded-lg border border-slate-200 p-3 text-sm"><p className="label">{fieldLabel(k)}</p><div className="grid gap-2 md:grid-cols-2"><div><p className="text-xs text-slate-400">Current</p><p className="whitespace-pre-wrap">{(profile as Record<string,unknown>)[k] as string}</p></div><div><p className="text-xs text-slate-400">From CV</p><p className="whitespace-pre-wrap text-indigo-800">{suggestions[k]}</p></div></div><div className="mt-2 flex gap-3"><button className="text-indigo-600 hover:underline" onClick={()=>apply([k])}>Use CV value</button><button className="text-slate-500 hover:underline" onClick={()=>dismiss(k)}>Keep current</button></div></div>)}</div></div>}
    <div className="card p-5"><div className="grid gap-4 md:grid-cols-2">{PROFILE_FIELDS.map(f=><label key={f.key} className={'long' in f?'md:col-span-2':''}><span className="label">{f.label}</span>{'long' in f?<textarea className={`field ${['work_experience','projects'].includes(f.key)?'min-h-40':'min-h-24'}`} value={profile[f.key]} onChange={e=>setProfile({...profile,[f.key]:e.target.value})}/>:<input className="field" value={profile[f.key]} onChange={e=>setProfile({...profile,[f.key]:e.target.value})}/>}</label>)}</div>
      <div className="mt-5 rounded-xl border border-dashed border-slate-300 p-4"><p className="font-semibold">Resume PDF {profile.resume_filename&&`— ${profile.resume_filename}`}</p><p className="mt-1 text-sm text-slate-500">PDF only, max 10 MB. Stored privately on this computer and attached to emails only if you choose. Uploading a new CV replaces the old one.</p><input className="mt-3 text-sm" type="file" accept="application/pdf,.pdf" disabled={loading==='upload'} onChange={e=>{upload(e.target.files?.[0]); e.target.value=''}}/>{loading==='upload'&&<p className="mt-2 text-sm text-indigo-700">Reading your CV…</p>}</div>
      <button className="btn-primary mt-5" disabled={loading==='profile'} onClick={save}>{loading==='profile'?'Saving…':'Save profile'}</button></div></>
}

function HistoryView({items,refresh}:{items:History[];refresh:()=>void}) {
  const color = (s:string) => s==='sent'?'text-emerald-700':s==='failed'?'text-red-700':'text-amber-700'
  return <><header className="mb-7 flex flex-wrap items-end justify-between gap-3"><div><h1 className="text-3xl font-bold">Email history</h1><p className="mt-2 text-slate-500">Every send attempt with its Gmail status.</p></div><button className="btn-secondary" onClick={refresh}>Refresh</button></header><div className="card overflow-x-auto"><table className="w-full text-left text-sm"><thead className="bg-slate-50 text-xs uppercase text-slate-500"><tr><th className="p-4">Date</th><th className="p-4">Recipient</th><th className="p-4">Role</th><th className="p-4">Subject</th><th className="p-4">Status</th></tr></thead><tbody>{items.map(i=><tr key={i.id} className="border-t align-top"><td className="p-4 whitespace-nowrap">{new Date(i.created_at.endsWith('Z')?i.created_at:i.created_at+'Z').toLocaleString()}</td><td className="p-4">{i.recipient}</td><td className="p-4">{[i.job_title,i.company].filter(Boolean).join(' @ ')||'—'}</td><td className="p-4">{i.subject}</td><td className="p-4"><span className={color(i.status)}>{i.status}</span>{i.error_message&&<p className="mt-1 max-w-xs text-xs text-red-600">{i.error_message}</p>}</td></tr>)}{!items.length&&<tr><td colSpan={5} className="p-8 text-center text-slate-500">No emails sent yet.</td></tr>}</tbody></table></div></> }
export default App
