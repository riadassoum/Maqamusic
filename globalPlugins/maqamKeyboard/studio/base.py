# -*- coding: UTF-8 -*-
"""What every group of studio actions shares: the sentence each returns, how a
refusal is said, and the way a change becomes an undo step."""

import functools

from . import model
from .i18n import _


class Cannot(Exception):
    """An action that cannot be done; the text says why, ready to speak."""


def speaks(method):
    """An action: returns the sentence to speak. If it cannot be done, whatever
    it had begun is taken back and the reason is the sentence."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Cannot as reason:
            self.history.rollback()
            return str(reason)
    return wrapper


class Actions(object):
    """Mixed into Studio (actions.py), which owns the attributes used here."""

    def _done(self, name, sentence, merge=None):
        self.history.commit(name, merge)
        self._revalidate()
        return sentence

    def _track(self, tid=None):
        t = self.project.track(tid or self.track_id) if (tid or self.track_id) else None
        if t is None:
            # Translators: spoken when an action needs a track and there is none.
            raise Cannot(_("There is no track selected."))
        return t

    def _plain_track(self, tid=None):
        """A track that can hold items."""
        t = self._track(tid)
        if t.kind != "track":
            # Translators: spoken when items are asked of a folder or the master.
            raise Cannot(_("{name} is a bus. It holds no items.").format(name=t.name))
        return t

    def _thawed(self, tid=None):
        t = self._plain_track(tid)
        if t.frozen:
            raise Cannot(self._frozen_text(t))
        return t

    @staticmethod
    def _frozen_text(t):
        # Translators: spoken when a frozen track is edited.
        return _("{name} is frozen. Unfreeze it first.").format(name=t.name)

    def _where(self, beat=None):
        return model.position_text(self.project, self.cursor if beat is None else beat)
