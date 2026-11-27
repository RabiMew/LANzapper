import { useCallback, useEffect, useState } from 'react';
import {
  ArrowUp,
  ChevronRight,
  Film,
  Folder,
  Loader2,
  Play,
  RefreshCw,
} from 'lucide-react';
import { ApiError, browseFiles } from '../services/api';
import type { FileBrowseResponse, FileEntry } from '../types/protocol';
import { formatFileSize } from '../utils/format';
import { hapticTap } from '../utils/haptics';

interface EpisodesTabProps {
  token: string | null;
  currentTitle: string;
  onUnauthorized: () => void;
  onOpenFile: (entry: FileEntry) => Promise<void>;
}

export function EpisodesTab({
  token,
  currentTitle,
  onUnauthorized,
  onOpenFile,
}: EpisodesTabProps) {
  const [data, setData] = useState<FileBrowseResponse | null>(null);
  const [currentPath, setCurrentPath] = useState<string | undefined>(undefined);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [openingPath, setOpeningPath] = useState<string | null>(null);

  const loadDirectory = useCallback(
    async (targetPath?: string) => {
      setLoading(true);
      setError(null);
      try {
        const res = await browseFiles(token, targetPath);
        setData(res);
        setCurrentPath(res.path || targetPath);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized();
          return;
        }
        setError(err instanceof Error ? err.message : '加载目录失败');
      } finally {
        setLoading(false);
      }
    },
    [onUnauthorized, token],
  );

  useEffect(() => {
    void loadDirectory(undefined);
  }, [loadDirectory]);

  const handleEntryClick = async (entry: FileEntry) => {
    hapticTap(14);
    if (entry.isDir) {
      await loadDirectory(entry.path);
      return;
    }
    setOpeningPath(entry.path);
    try {
      await onOpenFile(entry);
    } finally {
      setOpeningPath(null);
    }
  };

  const directories = data?.entries.filter((e) => e.isDir) ?? [];
  const videos = data?.entries.filter((e) => !e.isDir) ?? [];

  return (
    <section
      aria-label="本地文件夹选集"
      className="mx-auto flex h-full w-full max-w-md flex-col gap-2.5 px-3.5 py-2.5"
    >
      {/* Root Directory Chips */}
      {data && data.roots.length > 0 && (
        <div className="flex shrink-0 gap-2 overflow-x-auto pb-0.5">
          {data.roots.map((root) => {
            const isActive =
              currentPath &&
              currentPath.toLowerCase().startsWith(root.path.toLowerCase());
            return (
              <button
                key={root.path}
                type="button"
                onClick={() => {
                  hapticTap(10);
                  void loadDirectory(root.path);
                }}
                className={`tactile shrink-0 rounded-full border px-3.5 py-1.5 text-xs font-medium ${
                  isActive
                    ? 'border-indigo-500/45 bg-indigo-50 text-indigo-700 dark:border-indigo-400/45 dark:bg-indigo-500/20 dark:text-indigo-200'
                    : 'border-[var(--lz-border)] bg-lz-surface text-lz-secondary shadow-card-subtle'
                }`}
              >
                {root.name}
              </button>
            );
          })}
        </div>
      )}

      {/* Breadcrumb & Up Folder Bar */}
      <div className="flex shrink-0 items-center gap-2 rounded-2xl border border-[var(--lz-border)] bg-lz-card px-2.5 py-2 shadow-card-subtle">
        <button
          type="button"
          disabled={!data?.parent || loading}
          onClick={() => {
            if (!data?.parent) return;
            hapticTap(10);
            void loadDirectory(data.parent);
          }}
          aria-label="返回上一级目录"
          className="tactile flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-[var(--lz-border)] bg-lz-elevated text-lz-text disabled:opacity-35"
        >
          <ArrowUp className="h-4 w-4" />
        </button>

        <div className="min-w-0 flex-1">
          {data?.breadcrumbs && data.breadcrumbs.length > 0 ? (
            <div className="flex items-center gap-1 overflow-x-auto whitespace-nowrap text-xs font-medium text-lz-text">
              {data.breadcrumbs.map((crumb, idx) => {
                const isLast = idx === data.breadcrumbs.length - 1;
                return (
                  <span key={crumb.path} className="inline-flex items-center gap-1">
                    {idx > 0 && <ChevronRight className="h-3 w-3 shrink-0 text-lz-muted" />}
                    <button
                      type="button"
                      disabled={isLast || loading}
                      onClick={() => {
                        hapticTap(10);
                        void loadDirectory(crumb.path);
                      }}
                      className={`truncate ${
                        isLast
                          ? 'text-indigo-700 dark:text-indigo-200'
                          : 'text-lz-secondary hover:text-lz-text'
                      }`}
                    >
                      {crumb.name}
                    </button>
                  </span>
                );
              })}
            </div>
          ) : (
            <p className="truncate text-xs font-medium text-lz-text" title={data?.path || ''}>
              {data?.path || '媒体目录'}
            </p>
          )}
          <p className="text-[10px] text-lz-muted">
            {directories.length} 个文件夹 · {videos.length} 个视频
          </p>
        </div>

        <button
          type="button"
          disabled={loading}
          onClick={() => {
            hapticTap(10);
            void loadDirectory(currentPath);
          }}
          aria-label="刷新目录"
          className="tactile flex h-9 w-9 shrink-0 items-center justify-center rounded-xl border border-[var(--lz-border)] bg-lz-elevated text-lz-secondary"
        >
          <RefreshCw
            className={`h-4 w-4 ${loading ? 'animate-spin text-indigo-600 dark:text-indigo-400' : ''}`}
          />
        </button>
      </div>

      {/* File & Folder List */}
      <div className="oled-scroll min-h-0 flex-1 space-y-1.5 pr-0.5">
        {loading && !data ? (
          <div className="flex h-44 flex-col items-center justify-center gap-2 text-lz-muted">
            <Loader2 className="h-6 w-6 animate-spin text-indigo-600 dark:text-indigo-400" />
            <span className="text-xs">正在读取电脑本地目录…</span>
          </div>
        ) : error ? (
          <div className="flex h-44 flex-col items-center justify-center gap-3 rounded-2xl border border-[var(--lz-border)] bg-lz-card p-4 text-center shadow-card-subtle">
            <p className="text-xs text-rose-600 dark:text-rose-400">{error}</p>
            <button
              type="button"
              onClick={() => void loadDirectory(currentPath)}
              className="tactile rounded-xl border border-[var(--lz-border)] bg-lz-elevated px-4 py-2 text-xs font-medium text-lz-text"
            >
              重试
            </button>
          </div>
        ) : directories.length === 0 && videos.length === 0 ? (
          <div className="flex h-44 flex-col items-center justify-center gap-1.5 rounded-2xl border border-[var(--lz-border)] bg-lz-card text-center shadow-card-subtle">
            <Film className="h-6 w-6 text-lz-muted" />
            <p className="text-xs text-lz-secondary">当前目录没有可播放的视频文件</p>
          </div>
        ) : (
          <>
            {directories.map((dir) => (
              <button
                key={dir.path}
                type="button"
                onClick={() => void handleEntryClick(dir)}
                className="tactile flex min-h-[52px] w-full items-center gap-3 rounded-2xl border border-[var(--lz-border)] bg-lz-surface px-3.5 py-2.5 text-left shadow-card-subtle"
              >
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-500/15 text-amber-600 dark:bg-amber-500/10 dark:text-amber-300">
                  <Folder className="h-4 w-4" />
                </div>
                <span className="min-w-0 flex-1 truncate text-sm font-medium text-lz-text">
                  {dir.name}
                </span>
                <ChevronRight className="h-4 w-4 shrink-0 text-lz-muted" />
              </button>
            ))}

            {videos.map((file) => {
              const isPlaying =
                Boolean(currentTitle) &&
                (currentTitle.includes(file.name) ||
                  file.name.includes(currentTitle));
              const isOpening = openingPath === file.path;

              return (
                <button
                  key={file.path}
                  type="button"
                  disabled={Boolean(openingPath)}
                  onClick={() => void handleEntryClick(file)}
                  className={`tactile flex min-h-[56px] w-full items-center gap-3 rounded-2xl border px-3.5 py-2.5 text-left ${
                    isPlaying
                      ? 'border-indigo-500/45 bg-indigo-50 dark:border-indigo-400/40 dark:bg-indigo-500/15'
                      : 'border-[var(--lz-border)] bg-lz-surface shadow-card-subtle'
                  }`}
                >
                  <div
                    className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${
                      isPlaying
                        ? 'bg-indigo-500/20 text-indigo-600 dark:bg-indigo-500/25 dark:text-indigo-300'
                        : 'bg-lz-elevated text-lz-secondary'
                    }`}
                  >
                    {isOpening ? (
                      <Loader2 className="h-4 w-4 animate-spin text-indigo-600 dark:text-indigo-400" />
                    ) : isPlaying ? (
                      <Play className="h-4 w-4 fill-current" />
                    ) : (
                      <Film className="h-4 w-4" />
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <p
                      className={`truncate text-sm font-medium ${
                        isPlaying ? 'text-indigo-700 dark:text-indigo-200' : 'text-lz-text'
                      }`}
                    >
                      {file.name}
                    </p>
                    <div className="mt-0.5 flex items-center gap-2 text-[11px] text-lz-muted">
                      <span className="tabular-nums">{formatFileSize(file.size)}</span>
                      {file.ext && (
                        <span className="uppercase">{file.ext.replace(/^\./, '')}</span>
                      )}
                      {isPlaying && (
                        <span className="font-medium text-indigo-600 dark:text-indigo-300">
                          正在播放
                        </span>
                      )}
                    </div>
                  </div>
                </button>
              );
            })}
          </>
        )}
      </div>
    </section>
  );
}
