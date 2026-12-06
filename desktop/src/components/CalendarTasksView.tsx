import React, { useCallback, useEffect, useState } from "react";
import { Calendar, CheckCircle2, Plus, RefreshCw, ShieldCheck } from "lucide-react";
import { bridgeApi } from "../api";
import { useAlertSelector } from "../stores/alertStore";
import { approvalStore } from "../stores/approvalStore";
import { layoutStore } from "../stores/layoutStore";
import { telemetryStore, useTelemetrySelector } from "../stores/telemetryStore";
import type { CalendarOverviewResponse } from "../types";
import { DailyBriefingCard } from "./DailyBriefingCard";

export const CalendarTasksView: React.FC = React.memo(() => {
  const killSwitch = useTelemetrySelector((s) => s.safety.kill_switch);
  const [data, setData] = useState<CalendarOverviewResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [queuedNotice, setQueuedNotice] = useState<string | null>(null);

  const [days, setDays] = useState(14);
  const [statusFilter, setStatusFilter] = useState("open");
  const [priorityFilter, setPriorityFilter] = useState("all");
  const [query, setQuery] = useState("");

  // Quick-add task form
  const [newTaskTitle, setNewTaskTitle] = useState("");
  const [newTaskPriority, setNewTaskPriority] = useState<"low" | "medium" | "high">("medium");
  const [newTaskDue, setNewTaskDue] = useState("");

  // Quick-add event form
  const [newEventTitle, setNewEventTitle] = useState("");
  const [newEventStart, setNewEventStart] = useState("");
  const [newEventEnd, setNewEventEnd] = useState("");
  const [newEventLocation, setNewEventLocation] = useState("");

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await bridgeApi.getCalendarOverview({
        days,
        status: statusFilter,
        priority: priorityFilter,
        query
      });
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [days, statusFilter, priorityFilter, query]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const queueAction = async (
    actionName: string,
    args: Record<string, unknown>,
    successMsg: string
  ) => {
    setError(null);
    setQueuedNotice(null);
    try {
      const res = await bridgeApi.previewAction({
        action_name: actionName,
        args,
        actor_id: "operator-ui"
      });
      const aid = typeof res.approval_id === "string" ? res.approval_id : "pending";
      setQueuedNotice(`${successMsg} (Approval ID: ${aid})`);
      void approvalStore.refreshQueue();
      void telemetryStore.refreshStatus();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleQueueCreateTask = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTaskTitle.trim()) return;
    await queueAction(
      "calendar_task_create",
      {
        title: newTaskTitle.trim(),
        priority: newTaskPriority,
        due_at: newTaskDue.trim() ? new Date(newTaskDue).toISOString() : null
      },
      "Task creation queued for operator approval"
    );
    setNewTaskTitle("");
    setNewTaskDue("");
  };

  const handleQueueCreateEvent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newEventTitle.trim() || !newEventStart.trim() || !newEventEnd.trim()) return;
    await queueAction(
      "calendar_event_create",
      {
        title: newEventTitle.trim(),
        start_at: new Date(newEventStart).toISOString(),
        end_at: new Date(newEventEnd).toISOString(),
        location: newEventLocation.trim()
      },
      "Event creation queued for operator approval"
    );
    setNewEventTitle("");
    setNewEventStart("");
    setNewEventEnd("");
    setNewEventLocation("");
  };

  const briefing = useAlertSelector((s) => s.briefing);
  const emailTriage = briefing?.email_triage;

  return (
    <section className="view-stack" aria-label="Calendar and Tasks" data-testid="calendar-tasks-view">
      <DailyBriefingCard />
      {emailTriage?.enabled ? (
        <div className="card" data-testid="calendar-email-triage-card">
          <div className="card-header">
            <h3>Inbox Triage (Read-Only · untrusted_data)</h3>
            <span className="badge badge-neutral">
              {emailTriage.unread_count ?? 0} unread · {emailTriage.high_priority_count ?? 0} urgent
            </span>
          </div>
          {(emailTriage.items ?? []).length > 0 ? (
            <ul className="agenda-list">
              {(emailTriage.items ?? []).slice(0, 5).map((mail) => (
                <li key={mail.id} className="agenda-item">
                  <strong>{mail.subject}</strong> — <span className="muted-note">{mail.from}</span>
                  <div className="muted-note">{mail.snippet}</div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted-note">No unread triage items.</p>
          )}
        </div>
      ) : null}

      <div className="card">
        <div className="card-header">
          <div className="safety-left">
            <Calendar size={16} aria-hidden="true" />
            <h2>Calendar &amp; Task Board</h2>
            {data ? (
              <span
                className={`badge ${
                  data.status === "healthy" ? "badge-live" : "badge-unavailable"
                }`}
              >
                {data.status}
              </span>
            ) : null}
          </div>
          <div className="action-row">
            <select
              className="select-input"
              aria-label="Event window days"
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
            >
              <option value={7}>Next 7 days</option>
              <option value={14}>Next 14 days</option>
              <option value={30}>Next 30 days</option>
            </select>
            <button
              type="button"
              className="btn btn-sm"
              disabled={loading}
              onClick={() => void loadOverview()}
              data-testid="calendar-refresh-btn"
            >
              <RefreshCw size={12} aria-hidden="true" />
              <span>Refresh</span>
            </button>
          </div>
        </div>

        {error ? <div className="error-banner">{error}</div> : null}
        {queuedNotice ? (
          <div className="notice-banner" data-testid="calendar-queued-banner">
            <span>{queuedNotice}</span>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              onClick={() => {
                layoutStore.setActiveTab("approvals");
                void approvalStore.refreshQueue();
              }}
            >
              <ShieldCheck size={12} aria-hidden="true" />
              <span>Review in Approvals</span>
            </button>
          </div>
        ) : null}

        <div className="two-col-grid">
          <div className="subpanel">
            <h3>Upcoming Events Agenda ({data?.events.length ?? 0})</h3>
            {data?.events.length ? (
              <ul className="agenda-list">
                {data.events.map((ev) => (
                  <li key={ev.event_id} className="agenda-item" data-testid={`cal-event-${ev.event_id}`}>
                    <div className="agenda-item-top">
                      <strong>{ev.title}</strong>
                      <span className="badge badge-neutral">{ev.source ?? "local"}</span>
                    </div>
                    <div className="muted-note">
                      {ev.start_at} → {ev.end_at}
                      {ev.location ? ` · ${ev.location}` : ""}
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted-note">No upcoming events in the selected window.</p>
            )}

            <form className="quick-add-form" onSubmit={(e) => void handleQueueCreateEvent(e)}>
              <h4>Propose Event (Approval-Gated)</h4>
              <div className="form-row">
                <input
                  type="text"
                  className="text-input"
                  placeholder="Event title"
                  value={newEventTitle}
                  onChange={(e) => setNewEventTitle(e.target.value)}
                  data-testid="calendar-new-event-title"
                />
                <input
                  type="text"
                  className="text-input"
                  placeholder="Location (optional)"
                  value={newEventLocation}
                  onChange={(e) => setNewEventLocation(e.target.value)}
                />
              </div>
              <div className="form-row">
                <input
                  type="datetime-local"
                  className="text-input"
                  aria-label="Event start"
                  value={newEventStart}
                  onChange={(e) => setNewEventStart(e.target.value)}
                />
                <input
                  type="datetime-local"
                  className="text-input"
                  aria-label="Event end"
                  value={newEventEnd}
                  onChange={(e) => setNewEventEnd(e.target.value)}
                />
                <button
                  type="submit"
                  className="btn btn-sm btn-primary"
                  disabled={killSwitch || !newEventTitle.trim() || !newEventStart || !newEventEnd}
                  data-testid="calendar-queue-event-btn"
                >
                  <Plus size={12} aria-hidden="true" />
                  <span>Queue Event</span>
                </button>
              </div>
            </form>
          </div>

          <div className="subpanel">
            <div className="card-header">
              <h3>Task Board ({data?.tasks.length ?? 0})</h3>
              <div className="action-row">
                <select
                  className="select-input"
                  aria-label="Filter tasks by status"
                  value={statusFilter}
                  onChange={(e) => setStatusFilter(e.target.value)}
                  data-testid="task-status-filter"
                >
                  <option value="all">All Statuses</option>
                  <option value="open">Open</option>
                  <option value="in_progress">In Progress</option>
                  <option value="completed">Completed</option>
                  <option value="cancelled">Cancelled</option>
                </select>
                <select
                  className="select-input"
                  aria-label="Filter tasks by priority"
                  value={priorityFilter}
                  onChange={(e) => setPriorityFilter(e.target.value)}
                  data-testid="task-priority-filter"
                >
                  <option value="all">All Priorities</option>
                  <option value="high">High</option>
                  <option value="medium">Medium</option>
                  <option value="low">Low</option>
                </select>
              </div>
            </div>

            <div className="form-row">
              <input
                type="search"
                className="text-input"
                placeholder="Filter tasks..."
                aria-label="Search tasks"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
              />
            </div>

            {data?.tasks.length ? (
              <ul className="agenda-list">
                {data.tasks.map((task) => (
                  <li key={task.task_id} className="agenda-item" data-testid={`cal-task-${task.task_id}`}>
                    <div className="agenda-item-top">
                      <strong>{task.title}</strong>
                      <div className="action-row">
                        <span
                          className={`badge ${
                            task.priority === "high"
                              ? "badge-unavailable"
                              : task.priority === "medium"
                                ? "badge-stale"
                                : "badge-neutral"
                          }`}
                        >
                          {task.priority}
                        </span>
                        <span className="badge badge-neutral">{task.status}</span>
                        {task.status !== "completed" ? (
                          <button
                            type="button"
                            className="btn btn-sm"
                            disabled={killSwitch}
                            onClick={() =>
                              void queueAction(
                                "calendar_task_complete",
                                { task_id: task.task_id, title: task.title },
                                `Task completion queued for "${task.title}"`
                              )
                            }
                            data-testid={`complete-task-${task.task_id}`}
                          >
                            <CheckCircle2 size={12} aria-hidden="true" />
                            <span>Complete</span>
                          </button>
                        ) : null}
                      </div>
                    </div>
                    {task.due_at ? (
                      <div className="muted-note">Due: {task.due_at}</div>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted-note">No tasks matching current filters.</p>
            )}

            <form className="quick-add-form" onSubmit={(e) => void handleQueueCreateTask(e)}>
              <h4>Propose Task (Approval-Gated)</h4>
              <div className="form-row">
                <input
                  type="text"
                  className="text-input"
                  placeholder="Task title..."
                  value={newTaskTitle}
                  onChange={(e) => setNewTaskTitle(e.target.value)}
                  data-testid="calendar-new-task-title"
                />
                <select
                  className="select-input"
                  aria-label="New task priority"
                  value={newTaskPriority}
                  onChange={(e) =>
                    setNewTaskPriority(e.target.value as "low" | "medium" | "high")
                  }
                >
                  <option value="high">High</option>
                  <option value="medium">Medium</option>
                  <option value="low">Low</option>
                </select>
                <input
                  type="datetime-local"
                  className="text-input"
                  aria-label="New task due date"
                  value={newTaskDue}
                  onChange={(e) => setNewTaskDue(e.target.value)}
                />
                <button
                  type="submit"
                  className="btn btn-sm btn-primary"
                  disabled={killSwitch || !newTaskTitle.trim()}
                  data-testid="calendar-queue-task-btn"
                >
                  <Plus size={12} aria-hidden="true" />
                  <span>Queue Task</span>
                </button>
              </div>
            </form>
          </div>
        </div>
      </div>
    </section>
  );
});

CalendarTasksView.displayName = "CalendarTasksView";
