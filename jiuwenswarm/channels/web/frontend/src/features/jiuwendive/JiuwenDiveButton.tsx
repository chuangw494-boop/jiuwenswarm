import { useLayoutEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AudioLines, FolderSearch, LoaderCircle, Square } from 'lucide-react';
import { useAdaptiveTooltip } from '../../hooks/useAdaptiveTooltip';
import type { JiuwenDiveBridge } from '../../types/electron';
import { JiuwenDiveSession, type JiuwenDiveStatus } from './session';
import './JiuwenDiveButton.css';

interface Props {
  bridge: JiuwenDiveBridge;
  configured: boolean;
  onActive: (active: boolean) => void;
  onError: (message: string) => void;
}

type Activity = { phase: JiuwenDiveStatus | 'stopping'; detail?: string };

// A conversation switch replaces the entire composer. Own listening at
// document scope, while the latest mounted buttons subscribe to the same HUD.
type Subscriber = {
  update: (activity: Activity | null) => void;
  active: Props['onActive'];
  error: Props['onError'];
};

class VoiceOwner {
  session: JiuwenDiveSession | null = null;
  activity: Activity | null = null;
  readonly subscribers = new Set<Subscriber>();

  publish(activity: Activity | null, error?: string) {
    const changed = Boolean(this.activity) !== Boolean(activity);
    this.activity = activity;
    for (const listener of this.subscribers) {
      listener.update(activity);
      if (changed) listener.active(Boolean(activity));
      if (error) listener.error(error);
    }
  }
}

const owners = new WeakMap<Window, VoiceOwner>();

function pageOwner() {
  let owner = owners.get(window);
  if (!owner) {
    owner = new VoiceOwner();
    owners.set(window, owner);
  }
  return owner;
}

export function JiuwenDiveButton({ bridge, configured, onActive, onError }: Props) {
  const { t } = useTranslation();
  const { tooltip, handlers } = useAdaptiveTooltip();
  const [owner] = useState(pageOwner);
  const [activity, setActivity] = useState<Activity | null>(owner.activity);
  const active = activity !== null;
  const label = active ? t('chat.jiuwendive.stop') : t('chat.jiuwendive.open');

  useLayoutEffect(() => {
    const listener = { update: setActivity, active: onActive, error: onError };
    owner.subscribers.add(listener);
    setActivity(owner.activity);
    if (owner.session) onActive(true);
    return () => {
      owner.subscribers.delete(listener);
    };
  }, [owner, onActive, onError]);

  useLayoutEffect(() => {
    if (!configured) void owner.session?.stop('setup');
  }, [configured, owner]);

  function toggle() {
    if (owner.session) {
      owner.publish({ phase: 'stopping' });
      void owner.session.stop();
      return;
    }
    if (!configured) return onError(t('chat.jiuwendive.errors.setup'));
    const page = window;
    // The native monitor handles double Escape across all applications.
    const stop = () => void current.stop();
    const current = new JiuwenDiveSession(
      bridge,
      (phase, detail) => {
        if (owner.session !== current || owner.activity?.phase === 'stopping') return;
        const message = phase === 'retry' ? t(`chat.jiuwendive.recovery.${detail}`) : detail;
        owner.publish({ phase, detail: message });
        bridge.status?.(current.id, phase, message);
      },
      error => {
        page.removeEventListener('pagehide', stop);
        if (owner.session !== current) return;
        owner.session = null;
        owner.publish(null, error ? t(`chat.jiuwendive.errors.${error}`) : undefined);
      },
    );
    owner.session = current;
    page.addEventListener('pagehide', stop, { once: true });
    owner.publish({ phase: 'starting' });
    void current.start();
  }

  const busy = activity && ['starting', 'transcribing', 'stopping'].includes(activity.phase);
  const status = activity ? t(`chat.jiuwendive.${activity.phase}`, { command: activity.detail }) : '';
  return (
    <>
      {!active && bridge.openStudio && (
        <button
          type="button"
          className="chat-input-btn"
          aria-label={t('chat.jiuwendive.files')}
          title={t('chat.jiuwendive.files')}
          data-testid="chat-panel-input-file-studio"
          onClick={async () => {
            const opened = await bridge.openStudio?.().catch(() => false);
            if (!opened) onError(t('chat.jiuwendive.filesError'));
          }}
        >
          <FolderSearch size={17} aria-hidden />
        </button>
      )}
      {activity && (
        <span
          className="jiuwendive-status"
          role="status"
          aria-atomic="true"
          data-testid="chat-panel-jiuwendive-status"
          data-variant={activity.phase}
        >
          {busy ? <LoaderCircle size={14} className="chat-input-btn-icon--spin" aria-hidden /> :
            <AudioLines size={14} aria-hidden />}
          <span title={status}>{status}</span>
        </span>
      )}
      <button
        type="button"
        className={active ? 'chat-input-btn chat-input-btn--recording' : 'chat-input-btn jiuwendive-open'}
        aria-label={label}
        aria-pressed={active}
        data-tooltip={label}
        data-testid="chat-panel-input-jiuwendive"
        {...handlers}
        onClick={toggle}
      >
        {active
          ? <Square className="chat-input-btn-icon" fill="currentColor" aria-hidden />
          : (
            <svg className="chat-input-btn-icon" viewBox="0 0 24 24" fill="currentColor" aria-hidden>
              <path fillRule="evenodd" d="M5.1 3.8a6.6 6.6 0 0 1 9.5-1.1 6.6 6.6 0 0 1 6.2 8.4 6.6 6.6 0 0 1-5.6 9.7A6.6 6.6 0 0 1 5 18.6a6.6 6.6 0 0 1-2.3-9.3 6.6 6.6 0 0 1 2.4-5.5Zm4.1 5.4v5.6c0 1.2 1.2 1.9 2.2 1.3l5-2.8c1-.6 1-2 0-2.6l-5-2.8c-1-.6-2.2.1-2.2 1.3Z" />
            </svg>
          )}
      </button>
      {tooltip}
    </>
  );
}
