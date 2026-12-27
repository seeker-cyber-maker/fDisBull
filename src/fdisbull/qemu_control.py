"""Bounded QMP control for one owned offline VM; snapshots use native migration."""
from __future__ import annotations

import json
from pathlib import Path
import shlex
import socket
import threading
import time

from .debug_errors import DebuggerError
from .qemu_observation_authority import check_transport, transport_operation


class QMPCommandError(DebuggerError):
    """A correlated QMP command returned an error response."""


class QemuControl:
    def __init__(self,path,process,deadline,*,channel=None):
        self.socket=channel if channel is not None else socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.buffer=bytearray();self.sequence=0;self.lock=threading.Lock()
        self.operation_deadline=deadline
        try:
            if channel is None:
                while True:
                    remaining=deadline-time.monotonic()
                    if remaining<=0:raise TimeoutError('QMP initialization deadline expired')
                    self.socket.settimeout(remaining)
                    try:self.socket.connect(str(path));break
                    except (FileNotFoundError,ConnectionRefusedError):
                        if process.poll() is not None or time.monotonic()>=deadline:raise DebuggerError('QMP socket did not open')
                        time.sleep(min(.05,max(0,deadline-time.monotonic())))
            self.greeting=self._read(deadline)
            if 'QMP' not in self.greeting:raise DebuggerError('Invalid QMP greeting')
            self.call('qmp_capabilities',timeout_ms=max(1,int((deadline-time.monotonic())*1000)))
            self.operation_deadline=None
        except BaseException:
            self.close();raise

    def _read(self,deadline,max_reply_bytes=8*1024*1024):
        check_transport(self)
        if time.monotonic()>=deadline:raise TimeoutError('QMP deadline expired')
        while b'\n' not in self.buffer:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('QMP deadline expired')
            channel=check_transport(self)
            channel.settimeout(remaining)
            check_transport(self)
            chunk=channel.recv(65536)
            check_transport(self)
            if not chunk:raise DebuggerError('QMP channel closed')
            self.buffer.extend(chunk)
            first_newline=self.buffer.find(b'\n')
            if (first_newline if first_newline>=0 else len(self.buffer))>max_reply_bytes:
                raise DebuggerError('QMP reply exceeds budget')
        line,_,rest=self.buffer.partition(b'\n');self.buffer=bytearray(rest)
        if len(line)>max_reply_bytes:raise DebuggerError('QMP reply exceeds budget')
        value=json.loads(line)
        if not isinstance(value,dict):raise DebuggerError('Invalid QMP reply')
        return value

    def call(self,method,arguments=None,timeout_ms=30000,*,max_reply_bytes=8*1024*1024):
        if type(timeout_ms) is not int or not 1<=timeout_ms<=600000:raise ValueError('QMP timeout must be 1..600000 ms')
        if type(max_reply_bytes) is not int or not 1<=max_reply_bytes<=64*1024*1024:raise ValueError('QMP reply budget must be 1..67108864 bytes')
        deadline=time.monotonic()+timeout_ms/1000
        shared=getattr(self,'operation_deadline',None)
        if shared is not None:deadline=min(deadline,shared)
        if type(method) is str and method == 'x-fdisbull-take-pending-events':
            return self._call_pending(arguments,deadline)
        with transport_operation(self,'qmp',method,arguments,deadline) as control:
            deadline=control.deadline;arguments=control.arguments
            if control.max_reply_bytes is not None:max_reply_bytes=min(max_reply_bytes,control.max_reply_bytes)
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TimeoutError('QMP operation deadline expired before dispatch')
            if not self.lock.acquire(timeout=remaining):raise TimeoutError('QMP is busy')
            dispatched=False;completed=False
            try:
                self.sequence+=1;request={'execute':method,'id':self.sequence}
                if arguments is not None:request['arguments']=arguments
                wire=json.dumps(request,separators=(',',':')).encode()+b'\n'
                remaining=deadline-time.monotonic()
                if remaining<=0:raise TimeoutError('QMP operation deadline expired before dispatch')
                control.dispatch()
                channel=check_transport(self)
                channel.settimeout(remaining)
                check_transport(self)
                dispatched=True
                channel.sendall(wire)
                while True:
                    reply=self._read(deadline,max_reply_bytes)
                    if 'event' in reply:
                        control.event(reply)
                        continue
                    if reply.get('id')!=self.sequence:raise DebuggerError('Wrong QMP reply identity')
                    if ('error' in reply)==('return' in reply):raise DebuggerError('Invalid QMP result envelope')
                    completed=True
                    control.reply=reply
                    if 'error' in reply:raise QMPCommandError('QMP '+method+': '+json.dumps(reply['error']))
                    return reply['return']
            except BaseException:
                # A dispatched cont/stop/edit may already have taken effect. Close
                # an uncertain channel, allowing its machine owner to terminate;
                # never retry or consume a late response as another command's reply.
                if dispatched and not completed:self.close()
                raise
            finally:self.lock.release()

    def _call_pending(self, arguments, deadline):
        from .qemu_pending_events import COMMAND, PendingReply
        if arguments is not None and (type(arguments) is not dict or arguments):
            raise ValueError('Pending QMP events accept no arguments')
        pending = None
        dispatched = completed = False
        try:
            with transport_operation(self,'qmp',COMMAND,arguments,deadline) as control:
                deadline = control.deadline
                lock = self.lock
                remaining = deadline-time.monotonic()
                if remaining <= 0:
                    raise TimeoutError('Pending QMP deadline expired before lock admission')
                if not lock.acquire(timeout=remaining):
                    raise TimeoutError('QMP is busy')
                try:
                    if self.lock is not lock:
                        raise DebuggerError('Pending QMP original lock changed')
                    self.sequence += 1
                    request_id = self.sequence
                    if type(request_id) is not int or not 1 <= request_id < 1 << 64:
                        raise DebuggerError('Pending QMP request ID exhausted')
                    pending = PendingReply(self,control,request_id,deadline)
                    wire = json.dumps({'execute':COMMAND,'id':request_id},separators=(',',':')).encode()+b'\n'
                    control.dispatch()
                    pending.check()
                    channel = check_transport(self)
                    channel.settimeout(deadline-time.monotonic())
                    pending.check()
                    dispatched = True
                    channel.sendall(wire)
                    pending.check()
                    while True:
                        reply, size = pending.read()
                        if 'event' in reply:
                            pending.bare(reply,size)
                            continue
                        if 'error' in reply:
                            pending.error_reply(reply)
                        result = pending.deliver(reply)
                        break
                finally:
                    lock.release()
                pending.check()
            pending.check()
            completed = True
            return result
        except BaseException as error:
            if pending is not None:
                pending.attach(error)
                if dispatched and not completed and not pending.native_error:
                    try:pending.close_original()
                    except BaseException as cleanup:
                        try:error.pending_events_cleanup_error = type(cleanup).__name__
                        except BaseException:pass
            raise

    def save(self,path,timeout_ms=240000):
        path=Path(path).resolve()
        if path.exists():raise ValueError('Snapshot output already exists')
        deadline=time.monotonic()+timeout_ms/1000
        self.call('stop')
        if self.call('query-status')['running']:raise DebuggerError('VM did not stop for checkpoint')
        self.call('migrate',{'uri':'exec:/usr/bin/gzip -1 > '+shlex.quote(str(path))})
        while True:
            status=self.call('query-migrate')
            if status.get('status')=='completed':break
            if status.get('status') in ('failed','cancelled') or time.monotonic()>=deadline:
                raise DebuggerError('Native VM checkpoint failed: '+json.dumps(status))
            if path.exists() and path.stat().st_size>2*1024**3:raise DebuggerError('Native checkpoint exceeds 2 GiB')
            time.sleep(.05)
        self.call('cont')
        return {'format':'qemu-native-migration-gzip-1','qmp_status':status}

    def restore(self,path,timeout_ms=240000):
        path=Path(path).resolve(strict=True);deadline=time.monotonic()+timeout_ms/1000
        self.call('migrate-incoming',{'uri':'exec:/usr/bin/gzip -dc '+shlex.quote(str(path))})
        while True:
            status=self.call('query-status')
            if status['status']!='inmigrate':break
            if time.monotonic()>=deadline:raise TimeoutError('Native VM restore deadline expired')
            time.sleep(.05)
        if not status['running']:self.call('cont')
        return status

    def close(self):
        from .qemu_frame_read import close_frame_read_channel
        if close_frame_read_channel(self):return
        authority=getattr(self,'_observation_authority',None)
        if authority is not None:authority.invalidate('QMP channel closed')
        channel=self.socket if authority is None else authority.original_channel(self)
        if channel is not None:
            if authority is not None:
                from .qemu_session_revision import session_revision
                session_revision(authority.vm).effect()
            try:channel.close()
            finally:
                if self.socket is channel:self.socket=None
