"""Read only the two Qwiic ports from the pinned SparkFun SEN-15440 EAGLE files."""
import argparse
import hashlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET


FILES = {
    'sch': 'fc70cffeee1624bff6d2c877abede0673397b48d2da60f98ee96b59185dad630',
    'brd': '4b34fb80307cfd8d4008901a69409346b4d8c301a6afd522ce289ca682187e7c',
}


def read_source(hardware, suffix):
    path = hardware / ('Qwiic_Atmospheric_Sensor.' + suffix)
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != FILES[suffix]:
        raise ValueError(f'{path.name}: input differs from pinned SparkFun files')
    return ET.fromstring(data)


def get_snapshot(hardware):
    sch = read_source(hardware, 'sch').find('./drawing/schematic')
    brd = read_source(hardware, 'brd').find('./drawing/board')
    sch_ports = {p.attrib['name']: p for p in sch.findall('./parts/part')
                 if p.get('deviceset') == 'I2C_STANDARD' and p.get('device') == 'QWIIC'}
    pcb_ports = {e.attrib['name']: e for e in brd.findall('./elements/element')
                 if e.get('package') == 'JST04_1MM_RA'}
    if set(sch_ports) != {'J1', 'J2'} or set(pcb_ports) != set(sch_ports):
        raise ValueError('Expected both Qwiic connectors in the two source documents')

    sch_pads, parts = {}, {}
    for ref, part in sch_ports.items():
        library = sch.find(f"./libraries/library[@name='{part.attrib['library']}']")
        family = library.find(f"./devicesets/deviceset[@name='{part.attrib['deviceset']}']")
        device = family.find(f"./devices/device[@name='{part.attrib['device']}']")
        if device.attrib['package'] != pcb_ports[ref].attrib['package']:
            raise ValueError(f'{ref}: package disagreement')
        pads_by_pin = {(c.attrib['gate'], c.attrib['pin']): c.attrib['pad']
                       for c in device.findall('./connects/connect')}
        nets = {}
        for net in sch.findall('./sheets/sheet/nets/net'):
            for pinref in net.findall(f"./segment/pinref[@part='{ref}']"):
                pad = pads_by_pin[pinref.attrib['gate'], pinref.attrib['pin']]
                if pad in nets:
                    raise ValueError(f'{ref}.{pad}: duplicate schematic assignment')
                nets[pad] = net.attrib['name']
        sch_pads[ref] = nets
        element = pcb_ports[ref]
        pcb_pads = {}
        for signal in brd.findall('./signals/signal'):
            for contact in signal.findall(f"./contactref[@element='{ref}']"):
                pad = contact.attrib['pad']
                if pad in pcb_pads:
                    raise ValueError(f'{ref}.{pad}: duplicate PCB assignment')
                pcb_pads[pad] = signal.attrib['name']
        parts[ref] = {'pins': pcb_pads, 'x_mm': float(element.attrib['x']),
                      'y_mm': float(element.attrib['y']),
                      'side': 'bottom' if 'M' in element.get('rot', '') else 'top'}
    return {'schema': 1, 'components': parts, 'schematic_pins': sch_pads,
            'drc': {'sch_count': None, 'pcb_count': None}}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('hardware', type=Path, help='Pinned upstream Hardware directory')
    p.add_argument('output', type=Path, help='Snapshot path outside upstream')
    args = p.parse_args()
    if args.output.resolve().is_relative_to(args.hardware.resolve().parent):
        p.error('Write the snapshot outside the upstream checkout')
    snapshot = get_snapshot(args.hardware)
    args.output.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + '\n', encoding='utf-8')
