"""The categories of the lesson calendars (calendar-categories spec): which category an event gets, in ``rules.py``
(pure); setting it, in ``tagging.py`` (the ``calendar.tag_event`` handler); the categories and the rules are
``CalendarSettings`` in ``app/core/config.py``.

Import the modules as namespaces (``from app.services.calendar import rules``). The package imports only
``app.core``, ``app.integrations``, ``app.services.jobs`` and itself: no other domain (architecture test).
"""
