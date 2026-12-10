"""The categories of the lesson calendars (calendar-categories spec): which category an event gets, in ``rules.py``
(pure); setting it, in ``tagging.py`` (the ``calendar.tag_event`` handler); finding the events to set it on, in
``sync.py`` (the ``calendar.sync`` handler); bringing Graph in line with a mailbox - its category list and its
subscription - in ``subscriptions.py`` (the ``calendar.ensure_mailbox`` and ``calendar.renew_subscription`` handlers);
the mailboxes themselves in ``mailboxes.py``, what Graph's notifications store in ``notifications.py``, the kinds in
``jobs.py`` and the error catalog in ``errors.py``; the categories and the rules are ``CalendarSettings`` in
``app/core/config.py``.

Import the modules as namespaces (``from app.services.calendar import rules``). The package imports only
``app.core``, ``app.integrations``, ``app.services.jobs`` and itself: no other domain (architecture test).
"""
