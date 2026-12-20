import { usePrototype } from "../app/PrototypeProvider";
import { formatCairoClock, formatRelativeSeconds } from "../lib/format";
import { Icon } from "./Icon";

export function EventFeed({ limit = 8 }: { limit?: number }) {
  const { events } = usePrototype();
  const visibleEvents = events.slice(0, limit);

  return (
    <div className="event-feed" data-testid="event-feed">
      {visibleEvents.length === 0 ? (
        <p className="muted-copy">No events yet. Actions in the prototype will appear here.</p>
      ) : (
        <ul className="event-list">
          {visibleEvents.map((event) => (
            <li key={event.id} className="event-item">
              <span
                className={`event-dot event-dot--${event.severity}`}
                aria-hidden="true"
              />
              <div className="event-item__body">
                <div className="event-item__top">
                  <span className="event-type">{event.type}</span>
                  <time
                    className="event-time"
                    dateTime={event.occurredAt}
                    title={formatCairoClock(event.occurredAt)}
                  >
                    {formatRelativeSeconds(event.occurredAt)}
                  </time>
                </div>
                <p className="event-message">{event.message}</p>
              </div>
            </li>
          ))}
        </ul>
      )}
      <p className="panel-footnote">
        <Icon name="activity" size={13} />
        Simulated event stream · polling fallback shown for prototype
      </p>
    </div>
  );
}
