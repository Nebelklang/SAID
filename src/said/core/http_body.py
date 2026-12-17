"""Bounded cleanup for refused requests on local HTTP servers."""
def discard_rejected_body(self, size, maximum):
    # A queued body can reset an already sent 403/413 on Windows.
    if size is not None and 0 < size <= maximum:
        try:
            self.connection.settimeout(0.5)
            self.rfile.read(size)
        except OSError:
            pass
