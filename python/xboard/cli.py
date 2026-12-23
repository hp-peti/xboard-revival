"""Command line interface:  python -m xboard <command> ...

  ports                         list MIDI ports (Xboard ports are marked)
  identify                      ask the Xboard who it is
  show [N|active] [--json]      print a patch (default: the active edit buffer)
  set FIELD=VALUE ...           edit the active patch live, e.g.  controllers.0.cc=74  octave=5  name="Lead"
  get-bank FILE.xbb|.json       read the whole bank and save it
  put-bank FILE.xbb|.json       write a whole bank to the device
  get-patch N FILE.xbp|.json    save stored patch N (0 = active)
  put-patch FILE.xbp [N]        load a patch into the edit buffer (or store into N)
  convert IN OUT                convert between .xbb/.xbp and the JSON representation
  monitor                       print incoming MIDI (knobs, keys, wheels)
  raw "F0 18 42 00 dd 12 00 F7"  send any hex bytes ('dd' = device id) and print replies for --wait s
  simulate [--virtual NAME]     run a simulated Xboard on a virtual MIDI port
  fields                        list every editable field with ranges

Port selection: --in/--out take an index, exact name or substring; by default the
port whose name contains "Xboard" is used. --sim [--model xboard25|xboard49|xboard61] runs everything against an
in-process simulated Xboard (no hardware needed).
"""
from __future__ import annotations

import argparse
import json
import sys
import time

from . import protocol as P
from .client import XboardClient
from .transport import TransportError, guess_xboard_ports, list_ports, loopback_pair, open_transport


def _client(args) -> XboardClient:
    if args.sim:
        from .simulator import SimulatedXboard
        host, dev = loopback_pair(threaded=True)
        SimulatedXboard(model=args.model).attach(dev)
        client = XboardClient(host)
    else:
        client = XboardClient(open_transport(args.inp, args.out, backend=args.backend), timeout=args.timeout,
                              retries=args.retries, send_delay=args.delay / 1000.0)
    if args.verbose:
        client.log = lambda d, b: print('%s %s' % ('->' if d == 'out' else '<-', b.hex(' ')), file=sys.stderr)
    client.identify()
    return client


def _parse_value(info: P.FieldInfo, text: str):
    if info.encoding == 'ascii':
        return text
    try:
        return int(text, 0)
    except ValueError:
        return info.from_display(text)


def _resolve(patch: P.PatchImage, zones: P.ZonesImage, path: str):
    """'controllers.3.cc' / 'pitch_wheel.mode' / 'zones.1.low_note' / 'zones_enable' -> (record, field name)."""
    parts = path.split('.')
    root = zones if parts[0] in ('zones', 'zones_enable', 'octave_transpose_mode') else patch
    rec = root
    while len(parts) > 1:
        head = parts.pop(0)
        if head.isdigit():
            rec = rec[int(head)]
        elif isinstance(rec, P.PatchImage) and head in [it['key'] for it in P.ControllerRecord.ITEMS]:
            rec = rec.controller_by_key(head)
        else:
            rec = getattr(rec, head)
    return rec, parts[0]


def _load_any(path):
    with open(path, 'rb') as fh:
        data = fh.read()
    if path.lower().endswith('.json'):
        doc = json.loads(data.decode('utf-8'))
        if doc.get('format') == 'xboard-bank':
            return P.BankFile(P.BankImage.from_dict(doc['bank']), [P.PatchImage.from_dict(d) for d in doc['patches']],
                              [P.ZonesImage.from_dict(d) for d in doc['zones']])
        return P.PatchFile(P.PatchImage.from_dict(doc['patch']), P.ZonesImage.from_dict(doc['zones']) if 'zones' in doc else None)
    return P.read_file(data)


def _save_any(content, path):
    if path.lower().endswith('.json'):
        if isinstance(content, P.BankFile):
            doc = {'format': 'xboard-bank', 'spec_version': P.SPEC_VERSION, 'bank': content.bank.to_dict(),
                   'patches': [p.to_dict() for p in content.patches], 'zones': [z.to_dict() for z in content.zones]}
        else:
            doc = {'format': 'xboard-patch', 'spec_version': P.SPEC_VERSION, 'patch': content.patch.to_dict()}
            if content.zones is not None:
                doc['zones'] = content.zones.to_dict()
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(doc, fh, indent=1)
    else:
        with open(path, 'wb') as fh:
            fh.write(content.to_bytes())


def _print_patch(patch: P.PatchImage, zones: P.ZonesImage) -> None:
    print('Patch "%s"' % patch.name)
    for f in patch.FIELDS[1:]:
        print('  %-38s %s' % (f.label, f.to_display(getattr(patch, f.name))))
    print('  %-3s %-10s %-4s %-11s %-4s %-6s' % ('#', 'Name', 'Ch', 'Type', 'CC', 'Value'))
    for c in patch.controllers:
        vf = c.field('value14') if P.controller_is_14bit(c.mode) and c.mode != P.ControllerMode.NRPN else c.field('value')
        print('  %-3s %-10s %-4d %-11s %-4d %-6d %s' % (c.index + 1, c.label, c.channel + 1,
                                                        c.field('mode').to_display(c.mode), c.cc, getattr(c, vf.name), c.key))
    on = [p for p in patch.programs if p.enable]
    print('  Program changes: ' + (', '.join('ch%d=%d (bank %d/%d)' % (p.index + 1, p.program, p.bank_msb, p.bank_lsb) for p in on) or 'none'))
    print('Zones: %s, octave transpose %s' % ('on' if zones.zones_enable else 'off', zones.field('octave_transpose_mode').to_display(zones.octave_transpose_mode)))
    for z in zones.zones:
        print('  Zone %d %-3s ch%-2d %s..%s vel %d..%d transpose %+d' % (z.index + 1, 'on' if z.enable else 'off', z.channel + 1,
              P.note_name(z.low_note), P.note_name(z.high_note), z.low_velocity, z.high_velocity, z.transpose - 128))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog='python -m xboard', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--in', dest='inp', help='MIDI input port (index, name or substring)')
    ap.add_argument('--out', help='MIDI output port (defaults to --in)')
    ap.add_argument('--backend', default='auto', choices=['auto', 'rtmidi', 'mido'])
    ap.add_argument('--timeout', type=float, default=1.0, help='reply timeout in seconds (default 1.0, as the original)')
    ap.add_argument('--retries', type=int, default=1)
    ap.add_argument('--delay', type=float, default=0.0, help='milliseconds between outgoing messages')
    ap.add_argument('--sim', action='store_true', help='use an in-process simulated Xboard (no hardware)')
    ap.add_argument('--model', default='xboard61', choices=[m['id'] for m in P.MODELS], help='model for --sim / simulate')
    ap.add_argument('-v', '--verbose', action='store_true', help='hex-dump all SysEx traffic')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('ports')
    sub.add_parser('identify')
    sp = sub.add_parser('show'); sp.add_argument('which', nargs='?', default='active'); sp.add_argument('--json', action='store_true')
    sp = sub.add_parser('set'); sp.add_argument('assignments', nargs='+'); sp.add_argument('--store', action='store_true', help='also store into the current location')
    sp = sub.add_parser('get-bank'); sp.add_argument('file')
    sp = sub.add_parser('put-bank'); sp.add_argument('file')
    sp = sub.add_parser('get-patch'); sp.add_argument('number', type=int); sp.add_argument('file')
    sp = sub.add_parser('put-patch'); sp.add_argument('file'); sp.add_argument('number', type=int, nargs='?', default=0)
    sp = sub.add_parser('convert'); sp.add_argument('src'); sp.add_argument('dst')
    sub.add_parser('monitor')
    sp = sub.add_parser('raw'); sp.add_argument('hex'); sp.add_argument('--wait', type=float, default=1.0)
    sp = sub.add_parser('simulate'); sp.add_argument('--virtual', default='Xboard 61 (Simulated)')
    sub.add_parser('fields')
    args = ap.parse_args(argv)

    try:
        if args.cmd == 'ports':
            ins, outs = list_ports()
            gi, go = guess_xboard_ports(ins, outs)
            print('Inputs:')
            for i, n in enumerate(ins):
                print('  %2d %s%s' % (i, n, '   <- Xboard' if n == gi else ''))
            print('Outputs:')
            for i, n in enumerate(outs):
                print('  %2d %s%s' % (i, n, '   <- Xboard' if n == go else ''))
            return 0
        if args.cmd == 'fields':
            for cls in (P.PatchImage, P.ControllerRecord, P.ProgramRecord, P.ZonesImage, P.ZoneRecord, P.BankImage):
                print(cls.__name__)
                for f in cls.FIELDS:
                    rng = '%d chars' % f.length if f.encoding == 'ascii' else '%s..%s' % (f.min, f.max)
                    print('  %-28s %-9s %-10s %s' % (f.name, f.encoding, rng, f.label))
            return 0
        if args.cmd == 'convert':
            _save_any(_load_any(args.src), args.dst)
            print('wrote', args.dst)
            return 0
        if args.cmd == 'simulate':
            from .simulator import run_virtual
            run_virtual(args.virtual, args.model)
            return 0

        client = _client(args)
        ident = client.identity
        if args.cmd == 'identify':
            print('%s, device id %d, firmware %s (%s)' % (ident.model['name'] if ident.model else 'unknown', ident.device_id,
                                                        ident.firmware.hex(' '), ident.firmware_text))
        elif args.cmd == 'show':
            loc = 0 if args.which == 'active' else int(args.which)
            patch, zones = client.request_patch(loc), client.request_zones(loc)
            if args.json:
                print(json.dumps({'format': 'xboard-patch', 'spec_version': P.SPEC_VERSION, 'patch': patch.to_dict(), 'zones': zones.to_dict()}, indent=1))
            else:
                _print_patch(patch, zones)
        elif args.cmd == 'set':
            patch, zones = client.request_patch(0), client.request_zones(0)
            for a in args.assignments:
                path, _, text = a.partition('=')
                rec, name = _resolve(patch, zones, path)
                setattr(rec, name, _parse_value(rec.field(name), text))
            client.send_patch(0, patch)
            client.send_zones(0, zones)
            if args.store:
                cur = client.request_bank_settings().current_patch
                client.send_patch(cur, patch)
                client.send_zones(cur, zones)
            print('ok')
        elif args.cmd == 'get-bank':
            st = client.read_all(progress=lambda i, n, w: print('\r%3d/%d %-20s' % (i, n, w), end='', file=sys.stderr))
            print(file=sys.stderr)
            _save_any(st.to_bank_file(), args.file)
            print('saved bank "%s" to %s' % (st.bank.name, args.file))
        elif args.cmd == 'put-bank':
            content = _load_any(args.file)
            if not isinstance(content, P.BankFile):
                raise P.XboardError('%s is not a bank' % args.file)
            client.write_bank(content, progress=lambda i, n, w: print('\r%3d/%d %-20s' % (i, n, w), end='', file=sys.stderr))
            print(file=sys.stderr)
            print('wrote bank "%s"' % content.bank.name)
        elif args.cmd == 'get-patch':
            _save_any(P.PatchFile(client.request_patch(args.number), client.request_zones(args.number)), args.file)
            print('saved', args.file)
        elif args.cmd == 'put-patch':
            content = _load_any(args.file)
            if not isinstance(content, P.PatchFile):
                raise P.XboardError('%s is not a patch' % args.file)
            client.send_patch(args.number, content.patch)
            if content.zones is not None:
                client.send_zones(args.number, content.zones)
            print('sent "%s" to location %d' % (content.patch.name, args.number))
        elif args.cmd == 'raw':
            from .ui_common import describe_midi
            data = bytes(int(t, 16) if t.lower() != 'dd' else client.device_id for t in args.hex.replace(',', ' ').split())
            client.add_listener(lambda d: print('<- %s   [%s]' % (d.hex(' '), describe_midi(d))))
            print('-> %s' % data.hex(' '))
            client.transport.send(data)
            time.sleep(args.wait)
        elif args.cmd == 'monitor':
            print('Listening - move knobs, play keys. Ctrl-C to stop.')
            client.add_listener(lambda d: print(d.hex(' ')) if d[:1] != b'\xF0' else None)
            try:
                while True:
                    time.sleep(0.2)
            except KeyboardInterrupt:
                pass
        return 0
    except (P.XboardError, TransportError, ValueError, KeyError, OSError) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
