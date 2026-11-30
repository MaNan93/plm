"""Deterministic EDA symbols, bus/tap placement and obstacle-aware Manhattan wiring.

This renderer consumes a small directed netlist, never an image or hand-picked
coordinates. Rectangles used by the router include text, so labels are routing
obstacles just like cells. SVG generation needs only the Python standard library.
"""

from collections import defaultdict
from heapq import heappop, heappush
from html import escape
import json
import re


INK = '#111111'
SIGNAL = '#007B83'
CONTROL = '#6B3FA0'
LOGIC_FILL = '#E9E2F5'
PORT_FILL = '#D9D9D9'
FONT = 'Arial, Helvetica, Segoe UI, sans-serif'


def natural(value):
    return tuple((1, int(part)) if part.isdigit() else (0, part)
                 for part in re.split(r'(\d+)', value))


def text_width(text, size=16):
    # Conservative bounds for the requested sans-serif families. No host font
    # metrics are used, keeping SVG bytes identical across CLI/OS installations.
    return round(sum(size * (1.05 if ord(c) > 127 else 1 if c in 'MW@' else
                             .4 if c in " il.,:;!|'[]()" else .72) for c in text)) + 4


def inside(point, rect):
    x, y = point
    left, top, right, bottom = rect
    return left < x < right and top < y < bottom


def intersects(a, b, rect):
    left, top, right, bottom = rect
    if a[1] == b[1]:
        return top < a[1] < bottom and max(a[0], b[0]) > left and min(a[0], b[0]) < right
    return left < a[0] < right and max(a[1], b[1]) > top and min(a[1], b[1]) < bottom


def on_segment(point, a, b):
    return ((a[0] == b[0] == point[0] and min(a[1], b[1]) <= point[1] <= max(a[1], b[1])) or
            (a[1] == b[1] == point[1] and min(a[0], b[0]) <= point[0] <= max(a[0], b[0])))


def _mux_half_height(count):
    return 44 if count <= 2 else (count - 1) * 12 + 20


class Drawing:
    def __init__(self, title):
        self.title = title
        self.shapes, self.labels, self.obstacles, self.wires = [], [], [], []
        self.nodes, self.pins = {}, []

    def label(self, text, x, y, size=16, anchor='start', role='label'):
        width = text_width(text, size)
        left = x - (width if anchor == 'end' else width / 2 if anchor == 'middle' else 0)
        rect = (left - 4, y - size - 3, left + width + 4, y + 5)
        self.labels.append(dict(text=text, x=x, y=y, size=size, anchor=anchor, rect=rect, role=role))
        self.obstacles.append(rect)

    def shape(self, tag, attributes, body=''):
        attrs = ' '.join(f'{key.replace("_", "-")}="{escape(str(value), quote=True)}"'
                         for key, value in attributes.items())
        self.shapes.append(f'<{tag} {attrs}>{body}</{tag}>')

    def port(self, name, x, y, output=False):
        self.shape('polygon', dict(points=f'{x},{y-8} {x+18},{y-8} {x+27},{y} {x+18},{y+8} {x},{y+8}',
                                   fill=PORT_FILL, stroke=INK, stroke_width=2, data_port=name))
        self.label(name, x+35 if output else x-10, y+5, anchor='start' if output else 'end', role='port')
        return (x, y) if output else (x+27, y)

    def constant(self, value, pin, control=False):
        x, y = pin
        color = CONTROL if control else SIGNAL
        if control:
            points = f'{x-7},{y+25} {x+7},{y+25} {x},{y+12}'
            self.label(value, x-12, y+29, size=14, anchor='end', role='constant')
            wire = [(x,y+12), pin]
        else:
            points = f'{x-29},{y-7} {x-29},{y+7} {x-15},{y}'
            self.label(value, x-36, y+5, size=14, anchor='end', role='constant')
            wire = [(x-15,y), pin]
        self.shape('polygon', dict(points=points, fill='#FFFFFF', stroke=INK, stroke_width=2))
        self.wires.append(dict(net=f'constant:{value}:{x}:{y}', color=color, points=wire, local=True))

    def cell(self, key, node, x, y, input_ports, control=False):
        kind = node['kind']
        count = len(input_ports)
        height = (max(64, (count-1)*22+26) if kind in ('OR', 'CHOICE')
                  else _mux_half_height(count)*2 if kind == 'MUX' else 64)
        width = 70 if kind == 'OR' else 62
        title = node.get('caption', key)
        self.label(title, x+width if key.startswith('control:') else x+width/2,
                   y+height/2+28 if key.startswith('control:') else y-height/2-14, size=15,
                   anchor='end' if key.startswith('control:') else 'middle', role='instance')
        self.nodes[key] = dict(kind=kind, x=x, y=y, width=width, height=height)
        self.obstacles.append((x-8, y-height/2-8, x+width+8, y+height/2+8))
        attributes = dict(fill=LOGIC_FILL if kind in ('OR', 'GATE') else '#FFFFFF',
                          stroke=INK, stroke_width=2, data_node=key, data_kind=kind)
        if kind == 'MUX':
            half = height / 2
            half_i = round(half)
            self.shape('polygon', dict(attributes, points=f'{x},{y-half_i} {x+62},{y-half_i+18} {x+62},{y+half_i-18} {x},{y+half_i}'))
            if count == 2 and set(input_ports) == {'0', '1'}:
                ports = {'1': (x,y-21), '0': (x,y+21)}
                # Pin numbers live inside the symbol, away from the wire endpoint.
                self.shapes += [f'<text x="{x+10}" y="{y-16}" font-size="15">1</text>',
                                f'<text x="{x+10}" y="{y+26}" font-size="15">0</text>']
            else:
                ports = {}
                for i, port in enumerate(input_ports):
                    py = round(y + (i - (count - 1) / 2) * 24)
                    ports[port] = (x, py)
                    self.shapes.append(f'<text x="{x+10}" y="{py+5}" font-size="14">{escape(port)}</text>')
        elif kind == 'OR':
            half = height/2
            wire_color = CONTROL if key.startswith('control:') else SIGNAL
            for i in range(count):
                py = y+(i-(count-1)/2)*22
                self.shape('path', dict(d=f'M{x},{py} H{x+18}', fill='none',
                                        stroke=wire_color, stroke_width=2))
            path = (f'M{x},{y-half} Q{x+40},{y-half} {x+70},{y} '
                    f'Q{x+40},{y+half} {x},{y+half} Q{x+25},{y} {x},{y-half} Z')
            self.shape('path', dict(attributes, d=path))
            ports = {port: (x, y+(i-(count-1)/2)*22) for i, port in enumerate(input_ports)}
        else:
            self.shape('rect', dict(attributes, x=x, y=y-height/2, width=width, height=height))
            self.shapes.append(f'<text x="{x+width/2}" y="{y+5}" text-anchor="middle" font-size="14">'
                               + ('ICG' if kind == 'GATE' else 'SEL') + '</text>')
            ports = {port: (x,y+(i-(count-1)/2)*22) for i, port in enumerate(input_ports)}
        if control:
            select = (x+31, y+(round(height/2)-9 if kind == 'MUX' else height/2))
            self.label('s' if kind == 'MUX' else 'en', select[0]+9, select[1]+15,
                       size=14, role='pin')
            ports['select'] = select
        ports['out'] = (x+width,y)
        # Explicit short stubs give the router clearance from cell outlines.
        for port, pin in ports.items():
            if port == 'out':
                outer = (pin[0]+16,pin[1])
            elif port == 'select':
                outer = (pin[0], pin[1]+20)
            else:
                outer = (pin[0]-16,pin[1])
            self.pins.append(dict(node=key, port=port, point=pin, escape=outer))
        return ports


class Router:
    def __init__(self, drawing, width, height):
        self.drawing, self.width, self.height = drawing, width, height
        self.segments = []
        self.required = defaultdict(set)

    def add(self, net, points, color=SIGNAL, local=False):
        points = [tuple(p) for i,p in enumerate(points) if not i or tuple(p) != tuple(points[i-1])]
        if len(points) < 2:
            return
        self.drawing.wires.append(dict(net=net, color=color, points=points, local=local))
        self.segments.extend((a,b,net) for a,b in zip(points, points[1:]))

    def clear(self, a, b, net):
        if a[0] != b[0] and a[1] != b[1]:
            return False
        if any(intersects(a,b,rect) for rect in self.drawing.obstacles):
            return False
        horizontal = a[1] == b[1]
        for c,d,other in self.segments:
            if other == net:
                continue
            # A cross without a dot is legal; coincident tracks and T contacts
            # between different nets are never legal.
            if horizontal == (c[1] == d[1]):
                if horizontal and a[1] == c[1] and min(max(a[0],b[0]),max(c[0],d[0])) > max(min(a[0],b[0]),min(c[0],d[0])):
                    return False
                if not horizontal and a[0] == c[0] and min(max(a[1],b[1]),max(c[1],d[1])) > max(min(a[1],b[1]),min(c[1],d[1])):
                    return False
            if any(on_segment(p,a,b) for p in (c,d)):
                return False
        for other, points in self.required.items():
            if other != net and any(on_segment(point,a,b) for point in points):
                return False
        return True

    def route(self, net, start, end, color=SIGNAL):
        start, end = tuple(start), tuple(end)
        if start == end:
            return
        candidates = [[start,end]] if start[0] == end[0] or start[1] == end[1] else []
        candidates += [[start,(end[0],start[1]),end], [start,(start[0],end[1]),end]]
        # Local doglegs usually suffice; the visibility search below handles
        # routes which must go around cell names or an intervening cell.
        for x in (end[0]-24, start[0]+24, (start[0]+end[0])/2):
            candidates.append([start,(x,start[1]),(x,end[1]),end])
        for path in candidates:
            path = [p for i,p in enumerate(path) if not i or p != path[i-1]]
            if all(self.clear(a,b,net) for a,b in zip(path,path[1:])):
                self.add(net,path,color)
                return
        path = self.search(net,start,end)
        if path is None:
            raise ValueError(f'cannot route schematic net {net}: {start} -> {end}')
        self.add(net,path,color)

    def search(self, net, start, end):
        # Rectilinear visibility grid: obstacle edges, wire clearances and pin
        # coordinates. Restrict X to left-to-right travel for the clock path.
        xs = {start[0],end[0],24,self.width-24}
        ys = {start[1],end[1],50,self.height-24}
        for left,top,right,bottom in self.drawing.obstacles:
            xs.update((left-6,right+6))
            ys.update((top-6,bottom+6))
        for a,b,_ in self.segments:
            if a[0] == b[0]:
                xs.update((a[0]-10,a[0]+10))
            else:
                ys.update((a[1]-10,a[1]+10))
        xs = sorted(x for x in xs if min(start[0],end[0]) <= x <= max(start[0],end[0]))
        ys = sorted(y for y in ys if 44 <= y <= self.height-16)
        origin = (xs.index(start[0]),ys.index(start[1]),0)
        queue = [(0,0,origin)]
        costs, previous = {origin:0}, {}
        cache = {}
        while queue:
            _,cost,state = heappop(queue)
            ix,iy,direction = state
            if cost != costs[state]:
                continue
            point = (xs[ix],ys[iy])
            if point == end:
                path = [point]
                while state in previous:
                    state = previous[state]
                    path.append((xs[state[0]],ys[state[1]]))
                path.reverse()
                # Suppress collinear intermediate points.
                clean = [path[0]]
                for index,p in enumerate(path[1:-1],1):
                    if not (path[index-1][0] == p[0] == path[index+1][0] or
                            path[index-1][1] == p[1] == path[index+1][1]):
                        clean.append(p)
                return clean+[path[-1]]
            for nx,ny,axis in ((ix+1,iy,1),(ix,iy+1,2),(ix,iy-1,2)):
                if not (0 <= nx < len(xs) and 0 <= ny < len(ys)):
                    continue
                target = (xs[nx],ys[ny])
                # Visibility-grid vertices may lie on an existing wire. Cross
                # straight through that wire; never turn onto it at a vertex.
                if any(other != net and on_segment(point,a,b) and
                       axis == (1 if a[1] == b[1] else 2) for a,b,other in self.segments):
                    continue
                token = (point,target)
                if token not in cache:
                    cache[token] = self.clear(point,target,net)
                if not cache[token]:
                    continue
                next_cost = cost+abs(target[0]-point[0])+abs(target[1]-point[1])+(18 if direction and direction != axis else 0)
                next_state = (nx,ny,axis)
                if next_cost < costs.get(next_state,float('inf')):
                    costs[next_state],previous[next_state] = next_cost,state
                    heuristic = abs(end[0]-target[0])+abs(end[1]-target[1])
                    heappush(queue,(next_cost+heuristic,next_cost,next_state))
        return None


def junctions(wires):
    """Dots are degree >= 3 on one electrical net, never decorative endpoints."""
    segments = defaultdict(list)
    for wire in wires:
        for a,b in zip(wire['points'],wire['points'][1:]):
            if a != b:
                segments[wire['net']].append((tuple(a),tuple(b)))
    result = []
    for net, lines in segments.items():
        candidates = {point for line in lines for point in line}
        for a,b in lines:
            for c,d in lines:
                if a[1] == b[1] and c[0] == d[0]:
                    point = (c[0],a[1])
                    if on_segment(point,a,b) and on_segment(point,c,d):
                        candidates.add(point)
        for point in sorted(candidates):
            directions = set()
            for a,b in lines:
                if on_segment(point,a,b):
                    for end in (a,b):
                        dx,dy = end[0]-point[0],end[1]-point[1]
                        if dx or dy:
                            directions.add((0 if not dx else 1 if dx > 0 else -1,
                                            0 if not dy else 1 if dy > 0 else -1))
            if len(directions) >= 3:
                result.append(dict(net=net,point=point))
    return result


def render(nodes, edges, title, notes=(), group_direct=False):
    """Draw a clock/data DAG plus its scalar select/enable networks."""
    drawing = Drawing(title)
    incoming, outgoing = defaultdict(list), defaultdict(list)
    display = {key:dict(node) for key,node in nodes.items()}
    graph_edges = list(edges)
    # Route views may describe mutually exclusive alternatives at an output.
    # Give those alternatives a SEL block rather than shorting clock sources.
    for key,node in list(display.items()):
        parents = [(s,p) for s,t,p in edges if t == key]
        if node['kind'] == 'ROUTE' or node['kind'] == 'OUTPUT' and len(parents) > 1:
            cell = 'route-cell:'+key
            display[cell] = dict(kind='CHOICE',caption='mode / DPR',lines=[])
            graph_edges = [(s,cell,str(i)) if t == key else (s,t,p)
                           for i,(s,t,p) in enumerate(graph_edges)]
            if node['kind'] == 'ROUTE':
                # An intermediate generated clock has both a visible output
                # port and downstream consumers.
                graph_edges = [(cell if s == key else s,t,p) for s,t,p in graph_edges]
            graph_edges.append((cell,key,''))
            display[key]['kind'] = 'OUTPUT'
    for s,t,p in graph_edges:
        incoming[t].append((s,p))
        outgoing[s].append((t,p))
    cells = {key:node for key,node in display.items() if node['kind'] not in ('SOURCE','OUTPUT')}
    sources = sorted((key for key,node in display.items() if node['kind'] == 'SOURCE' and
                      not node['lines'][0].startswith("1'b")), key=lambda key:natural(display[key]['lines'][0]))
    controls = set()
    for node in cells.values():
        terms = node.get('control_terms') or ([node['control']] if node.get('control') else [])
        controls.update(term for term in terms if not term.startswith("1'b"))
    controls = sorted(controls,key=natural)
    max_input = max((text_width(display[s]['lines'][0]) for s in sources),default=0)
    max_input = max(max_input,max((text_width(c) for c in controls),default=0))
    port_x = max_input+30
    bus_start = port_x+60
    control_x = {name:bus_start+i*20 for i,name in enumerate(controls)}
    clock_x = {name:bus_start+len(controls)*20+40+i*28 for i,name in enumerate(sources)}
    left = max(clock_x.values(),default=bus_start+len(controls)*20)+110
    pitch = max(270,max((text_width(n.get('caption',key),15)+55 for key,n in cells.items()),default=270))
    distances = {}

    def distance(key, visiting=()):
        if key in visiting:
            raise ValueError('cyclic schematic netlist')
        if key not in distances:
            distances[key] = max((distance(t,visiting+(key,))+1 for t,_ in outgoing[key] if t in cells),default=0)
        return distances[key]

    depth = max((distance(key) for key in cells),default=0)
    positions = {}
    column_bottom = {}
    output_groups = [(key,node['lines'],incoming[key][0][0]) for key,node in display.items()
                     if node['kind'] == 'OUTPUT' and incoming[key]]
    primary, primary_groups, primary_lines, body_direct = {}, {}, {}, []
    for key,labels,parent in output_groups:
        if parent in sources and parent not in primary:
            primary[parent] = labels[0]
            primary_groups[parent] = key
            primary_lines[parent] = labels
        if parent in sources:
            remaining = labels[1:] if primary_groups[parent] == key else labels
            if remaining and not (group_direct and primary_groups[parent] == key):
                body_direct.append((key,remaining,parent))
    if group_direct:
        rails = {}
        rail_y = 78
        primary_bottom = 0
        for key in sources:
            if key in primary and primary_bottom:
                rail_y = max(rail_y, primary_bottom + 28)
            rails[key] = rail_y
            if key in primary:
                primary_bottom = rail_y + (len(primary_lines[key]) - 1) * 28
            rail_y += 30
        cursor = max(max(rails.values(),default=65)+48, primary_bottom+28 if primary_bottom else 0)
    else:
        rails = {key:78+i*30 for i,key in enumerate(sources)}
        cursor = max(rails.values(),default=65)+48
    direct_y = {}
    for key,labels,parent in body_direct:
        direct_y[key] = cursor
        cursor += len(labels)*28+6

    def place(key):
        nonlocal cursor
        if key in positions:
            return positions[key][1]
        children = sorted(((p,s) for s,p in incoming[key] if s in cells),
                          key=lambda item:(0 if item[0] == '1' else 1,natural(item[0])))
        child_y = [place(s) for _,s in children]
        y = round(sum(child_y)/len(child_y)) if child_y else cursor+62
        x = left+(depth-distance(key))*pitch
        count = len(incoming[key])
        half = (max(32,(count-1)*11+13) if cells[key]['kind'] in ('OR','CHOICE')
                else _mux_half_height(count) if cells[key]['kind'] == 'MUX' else 32)
        # A shared upstream clock can feed many distinct cells at one rank.
        # Those cells must get distinct rows, even when their sole parent has
        # one fixed Y coordinate (DPR fanout is a common example).
        y = max(y,column_bottom.get(x,0)+half+32)
        positions[key] = (x,y)
        column_bottom[x] = y+half+32
        bottom = y + (half + 32 if cells[key]['kind'] == 'MUX' and count > 2 else max(74,(count-1)*11+55))
        cursor = max(cursor, bottom)
        terms = cells[key].get('control_terms',[])
        if len(terms) > 1:
            cy = max(cursor+28,y+110)
            positions['control:'+key] = (x-130,cy)
            cursor = cy+52
        return y

    roots = [parent for _,_,parent in output_groups if parent in cells and not any(t in cells for t,_ in outgoing[parent])]
    for key in dict.fromkeys(roots):
        place(key)
        cursor += 16
    for key in cells:
        place(key)
    output_x = left+(depth+1)*pitch-70
    output_width = max((text_width(label) for _,labels,_ in output_groups for label in labels),default=100)
    width = max(850,output_x+output_width+70,text_width(title,26)+60)
    height = max(260,cursor+30)
    pin_map = {}
    control_cells = {}
    for key,node in cells.items():
        x,y = positions[key]
        ports = [p for _,p in incoming[key]]
        pin_map[key] = drawing.cell(key,node,x,y,ports,bool(node.get('control')))
        terms = node.get('control_terms',[])
        if len(terms) > 1:
            gate = 'control:'+key
            gx,gy = positions[gate]
            gate_node = dict(kind='OR',caption=node['control'])
            pin_map[gate] = drawing.cell(gate,gate_node,gx,gy,[str(i) for i in range(len(terms))])
            control_cells[key] = gate
    # All pins use escaped routing points; short stubs are kept as local wires.
    escapes = {(p['node'],p['port']):p['escape'] for p in drawing.pins}
    requests, root_taps = [],defaultdict(list)

    def request(source, target, net, color=SIGNAL):
        if isinstance(source,str):
            x = control_x[source[5:]] if source.startswith('ctrl:') else clock_x[source]
            point = (x,target[1])
            root_taps[source].append(point)
        else:
            point = source
        requests.append((net,point,target,color))

    for key,node in cells.items():
        for source,port in incoming[key]:
            pin = pin_map[key][port]
            if source in display and display[source]['kind'] == 'SOURCE' and display[source]['lines'][0].startswith("1'b"):
                drawing.constant(display[source]['lines'][0],pin)
                continue
            end = escapes[key,port]
            start = source if source in sources else escapes[source,'out']
            request(start,end,source)
            drawing.wires.append(dict(net=source,color=SIGNAL,points=[end,pin],local=True))
        control = node.get('control')
        if not control:
            continue
        pin,end = pin_map[key]['select'],escapes[key,'select']
        if control.startswith("1'b"):
            drawing.constant(control,pin,True)
        else:
            if key in control_cells:
                gate = control_cells[key]
                source = escapes[gate,'out']
                net = gate
                for i,term in enumerate(node['control_terms']):
                    gate_pin = pin_map[gate][str(i)]
                    gate_end = escapes[gate,str(i)]
                    if term.startswith("1'b"):
                        drawing.constant(term,gate_pin,True)
                    else:
                        request('ctrl:'+term,gate_end,'ctrl:'+term,CONTROL)
                        drawing.wires.append(dict(net='ctrl:'+term,color=CONTROL,points=[gate_end,gate_pin],local=True))
                drawing.wires.append(dict(net=net,color=CONTROL,points=[pin_map[gate]['out'],source],local=True))
            else:
                source,net = 'ctrl:'+control,'ctrl:'+control
            request(source,end,net,CONTROL)
            drawing.wires.append(dict(net=net,color=CONTROL,points=[end,pin],local=True))
    used_output_y = []
    output_taps = []
    split_x = output_x-28
    if group_direct:
        for parent in sources:
            if parent not in primary:
                continue
            rail_y = rails[parent]
            used_output_y.append(rail_y)
            extra = primary_lines[parent][1:]
            if not extra:
                continue
            extra_ports = []
            for index,label in enumerate(extra, 1):
                py = rail_y+index*28
                used_output_y.append(py)
                extra_ports.append(drawing.port(label,output_x,py,True))
            output_taps.append((parent,(split_x,rail_y),extra_ports))
    for key,labels,parent in output_groups:
        if parent in primary:
            if group_direct and primary_groups[parent] == key:
                continue
            labels = labels[1:] if primary_groups[parent] == key else labels
            if not labels:
                continue
            y = direct_y[key]
        elif parent in positions:
            y = positions[parent][1]
        else:
            y = cursor
        while any(abs(y-p) < 28 for p in used_output_y):
            y += 28
        ports = []
        for index,label in enumerate(labels):
            py = y+index*28
            while any(abs(py-p) < 28 for p in used_output_y):
                py += 28
            used_output_y.append(py)
            ports.append(drawing.port(label,output_x,py,True))
        if not ports:
            continue
        first = (split_x,ports[0][1])
        if parent in sources:
            request(parent,first,parent)
        elif parent in positions:
            request(escapes[parent,'out'],first,parent)
        else:
            drawing.constant(display[parent]['lines'][0],ports[0])
        output_taps.append((parent,first,ports))
    # Source input arrows and their complete horizontal top rails.
    source_ports = {}
    for key in sources:
        source_ports[key] = drawing.port(display[key]['lines'][0],port_x,rails[key])
        if key in primary:
            drawing.port(primary[key],output_x,rails[key],True)
    control_ports = {}
    occupied = []
    for name in controls:
        key = 'ctrl:'+name
        y = min((p[1] for p in root_taps[key]),default=height-40)
        while any(abs(y-other) < 28 for other in occupied):
            y += 28
        occupied.append(y)
        control_ports[key] = drawing.port(name,port_x,y)
    height = max(height,max(used_output_y+occupied+[height-40])+45,
                 max((label['rect'][3] for label in drawing.labels),default=0)+24)
    router = Router(drawing,width,height)
    for key,taps in root_taps.items():
        router.required[key].update(taps)
    for net,start,end,_ in requests:
        router.required[net].update((start,end))
    # Fixed trunks are established before routing branches, so other nets can
    # cross them but cannot accidentally join or share the same track.
    for key,start in source_ports.items():
        x,y = clock_x[key],rails[key]
        router.add(key,[start,(output_x if key in primary else x,y)])
        tap_y = [p[1] for p in root_taps[key]]
        if tap_y:
            router.add(key,[(x,y),(x,max(tap_y))])
    for key,start in control_ports.items():
        x = control_x[key[5:]]
        taps = [p[1] for p in root_taps[key]]+[start[1]]
        router.add(key,[start,(x,start[1])],CONTROL)
        router.add(key,[(x,min(taps)),(x,max(taps))],CONTROL)
    for key,(x,y) in positions.items():
        if key in control_cells.values():
            continue
        if key in pin_map:
            router.add(key,[pin_map[key]['out'],escapes[key,'out']],local=True)
    for net,start,end,color in requests:
        router.route(net,start,end,color)
    for net,first,ports in output_taps:
        router.add(net,[first,(first[0],ports[-1][1])])
        for port in ports:
            router.add(net,[(first[0],port[1]),port])
    dots = junctions(drawing.wires)
    metadata = dict(nodes=nodes,edges=edges,schematic=dict(width=width,height=height,
                    cells=drawing.nodes,pins=drawing.pins,labels=drawing.labels,
                    wires=drawing.wires,junctions=dots,
                    buses={key:dict(x=clock_x[key],start=rails[key],end=max([rails[key]]+[p[1] for p in root_taps[key]]))
                           for key in sources}))
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
           '<title>'+escape(title)+'</title>','<desc>'+escape(' '.join(notes))+'</desc>',
           '<metadata id="plm-clock-graph">'+escape(json.dumps(metadata,ensure_ascii=False,separators=(',',':')))+'</metadata>',
           '<rect width="100%" height="100%" fill="#FFFFFF"/>',
           f'<g font-family="{FONT}" fill="#000000">',
           f'<text x="24" y="34" font-size="26">{escape(title)}</text>']
    for wire in drawing.wires:
        points = ' '.join(f'{x},{y}' for x,y in wire['points'])
        svg.append(f'<polyline points="{points}" fill="none" stroke="{wire["color"]}" stroke-width="2" data-net="{escape(wire["net"],quote=True)}"/>')
    colors = {wire['net']:wire['color'] for wire in drawing.wires}
    for dot in dots:
        x,y = dot['point']
        svg.append(f'<circle cx="{x}" cy="{y}" r="4" fill="{colors[dot["net"]]}" data-net="{escape(dot["net"],quote=True)}"/>')
    svg.extend(drawing.shapes)
    for label in drawing.labels:
        svg.append(f'<text x="{label["x"]}" y="{label["y"]}" font-size="{label["size"]}" text-anchor="{label["anchor"]}">{escape(label["text"])}</text>')
    return '\n'.join(svg+['</g>','</svg>',''])
