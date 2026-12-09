"""Controller lifecycle regressions using real OS-Ken messages; no Mininet/root."""
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('sdn_lifecycle_runtime', ROOT / 'vm-source/rest_api_controller.py')
runtime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runtime)


class Datapath:
    def __init__(self, dpid):
        self.id = dpid
        self.ofproto = runtime.ofproto_v1_3
        from os_ken.ofproto import ofproto_v1_3_parser
        self.ofproto_parser = ofproto_v1_3_parser
        self.sent = []
        self.ports = {}
        self.xid = 0

    def set_xid(self, message):
        self.xid += 1
        message.xid = self.xid

    def send_msg(self, message):
        if message.xid is None:
            self.set_xid(message)
        self.sent.append(message)


def port(dpid, number, salt=0, live=True):
    value = (dpid * 256 + number + salt * 1000000) & ((1 << 40) - 1)
    mac = '02:' + ':'.join(f'{value:010x}'[i:i+2] for i in range(0, 10, 2))
    return SimpleNamespace(dpid=dpid, port_no=number, hw_addr=mac,
                           is_reserved=lambda: False, is_live=lambda: live)


def controller(capacity=100):
    with patch.dict(os.environ, SDN_TOPOLOGY='auto', SDN_LINK_CAPACITY_MBPS=str(capacity),
                    SDN_ROUTING_MODE='balanced', SDN_POLL_INTERVAL='5', SDN_CONGESTION_PERCENT='70'):
        with patch.object(runtime.hub, 'spawn', return_value=Mock()):
            instance = runtime.HostDiscoveryController()
    instance.logger = Mock()
    return instance


def connect(c, dpid, salt=0):
    dp = Datapath(dpid)
    ports = [port(dpid, n, salt) for n in range(1, 12)]
    dp.ports = {p.port_no: p for p in ports}
    c.switch_features(SimpleNamespace(msg=SimpleNamespace(datapath=dp)))
    c.switch_added(SimpleNamespace(switch=SimpleNamespace(dp=dp, ports=ports)))
    return dp


def add_link(c, a, b, pa=1, pb=1):
    event = SimpleNamespace(link=SimpleNamespace(src=c.datapaths[a].ports[pa],
                                               dst=c.datapaths[b].ports[pb]))
    c.link_added(event)
    return event


def settle(c):
    c.last_topology_change = time.monotonic() - 30


def arp_packet(c, dpid, mac, address, target, number=10, opcode=None):
    pkt = runtime.packet.Packet()
    pkt.add_protocol(runtime.ethernet.ethernet(dst='ff:ff:ff:ff:ff:ff', src=mac, ethertype=0x0806))
    pkt.add_protocol(runtime.arp.arp(opcode=opcode or runtime.arp.ARP_REQUEST,
                                   src_mac=mac, src_ip=address, dst_ip=target))
    pkt.serialize()
    c.handle_arp(SimpleNamespace(msg=SimpleNamespace(datapath=c.datapaths[dpid],
                                                    match={'in_port': number}, data=pkt.data)))


class TopologyLifecycleChecks(unittest.TestCase):
    def test_arbitrary_ids_and_subnet_route_without_topology_label(self):
        c = controller()
        connect(c, 17); connect(c, 73)
        add_link(c, 17, 73)
        settle(c)
        a, b = '00:00:00:aa:00:01', '00:00:00:bb:00:02'
        arp_packet(c, 17, a, '192.168.50.10', '192.168.50.20')
        self.assertIn('192.168.50.20', c.pending_arp)
        probes = [m for m in c.datapaths[73].sent if m.__class__.__name__ == 'OFPPacketOut']
        self.assertEqual(runtime.packet.Packet(probes[-1].data).get_protocol(runtime.arp.arp).src_ip, '0.0.0.0')
        arp_packet(c, 73, b, '192.168.50.20', '0.0.0.0', opcode=runtime.arp.ARP_REPLY)
        self.assertEqual(c.installed_paths[(a, b)], [17, 73])
        self.assertEqual(c.installed_paths[(b, a)], [73, 17])
        self.assertFalse(c.pending_arp)

    def test_early_host_event_can_be_relearned_from_arp_after_settling(self):
        c = controller(); dp = connect(c, 400)
        mac = '00:11:22:33:44:55'
        c.host_added(SimpleNamespace(host=SimpleNamespace(mac=mac, port=dp.ports[10])))
        self.assertNotIn(mac, c.hosts)
        settle(c)
        arp_packet(c, 400, mac, '172.16.0.10', '172.16.0.20')
        self.assertEqual(c.hosts[mac], {'switch': 400, 'port': 10})

    def test_inter_switch_ports_and_switch_macs_are_never_hosts(self):
        c = controller(); a = connect(c, 11); connect(c, 22)
        add_link(c, 11, 22); settle(c)
        self.assertFalse(c.learn_host('00:11:22:33:44:55', 11, 1))
        self.assertFalse(c.learn_host(a.ports[10].hw_addr, 11, 10))
        self.assertFalse(c.learn_host('ff:ff:ff:ff:ff:ff', 11, 10))
        self.assertFalse(c.hosts)

    def test_one_process_can_disconnect_grid_then_connect_fattree_then_custom(self):
        c = controller()
        shapes = [(list(range(1, 7)), [(1,2),(2,3),(3,6),(6,5),(2,5),(4,5),(1,4)]),
                  (list(range(1,21)), []), ([101, 205, 900], [(101,205),(205,900)])]
        for pod in range(4):
            for edge in (2*pod+1, 2*pod+2):
                for agg in (9+2*pod, 10+2*pod): shapes[1][1].append((edge,agg))
            for offset, agg in enumerate((9+2*pod,10+2*pod)):
                for core in (17+2*offset,18+2*offset): shapes[1][1].append((agg,core))
        for generation, (ids, edges) in enumerate(shapes, 1):
            connections = [connect(c, dpid, salt=generation) for dpid in ids]
            next_port = {dpid: 1 for dpid in ids}
            for a, b in edges:
                add_link(c, a, b, next_port[a], next_port[b])
                next_port[a] += 1; next_port[b] += 1
            settle(c)
            self.assertTrue(c.discovery_ready())
            self.assertEqual(c.network_generation, generation)
            self.assertEqual(c.graph.number_of_edges(), len(edges))
            a, b = '00:00:00:00:00:01', '00:00:00:00:00:02'
            self.assertTrue(c.learn_host(a, ids[0], 10))
            self.assertTrue(c.learn_host(b, ids[-1], 10))
            self.assertTrue(c.install_dynamic_route(a, b))
            c.last_reroute[(a,b)] = time.monotonic()
            c.bandwidth_data[(ids[0],1)] = {'tx_mbps': 8}
            for dp in connections:
                c.datapath_disconnected(SimpleNamespace(datapath=dp))
            for field in ('datapaths','hosts','arp_table','pending_arp','switch_ports',
                          'port_hw_addrs','installed_paths','route_priorities','last_reroute',
                          'bandwidth_data','port_snapshot','flow_details','flow_data'):
                self.assertFalse(getattr(c,field), field)
            self.assertFalse(c.graph)
            self.assertFalse(c.discovery_ready())

    def test_stale_leave_stats_and_link_delete_do_not_touch_reused_dpids(self):
        c = controller(); old = connect(c, 1, salt=1); connect(c, 2, salt=1)
        old_link = add_link(c,1,2)
        c.datapath_disconnected(SimpleNamespace(datapath=old))
        c.datapath_disconnected(SimpleNamespace(datapath=c.datapaths[2]))
        new = connect(c,1,salt=2); connect(c,2,salt=2); add_link(c,1,2)
        c.switch_removed(SimpleNamespace(switch=SimpleNamespace(dp=old)))
        c.datapath_disconnected(SimpleNamespace(datapath=old))
        c.link_removed(old_link)
        c.port_changed(runtime.event.EventPortModify(port(1,10,salt=1,live=False)))
        self.assertIn(10,c.switch_ports[1])
        settle(c)
        c.host_added(SimpleNamespace(host=SimpleNamespace(mac='00:de:ad:be:ef:01',port=old.ports[10])))
        self.assertNotIn('00:de:ad:be:ef:01',c.hosts)
        stale = SimpleNamespace(msg=SimpleNamespace(datapath=old,body=[]))
        c.flow_stats_reply(stale); c.port_stats_reply(stale)
        self.assertIs(c.datapaths[1],new)
        self.assertTrue(c.graph.has_edge(1,2))
        self.assertFalse(c.flow_data)
        self.assertFalse(c.bandwidth_data)

    def test_reconnection_clears_old_rules_and_keeps_other_switches(self):
        c = controller(); old = connect(c,11); other = connect(c,22)
        add_link(c,11,22); settle(c)
        self.assertTrue(c.learn_host('00:01:02:03:04:05',11,10))
        replacement = connect(c,11,salt=1)
        c.switch_removed(SimpleNamespace(switch=SimpleNamespace(dp=old)))
        self.assertIs(c.datapaths[11],replacement)
        self.assertIs(c.datapaths[22],other)
        self.assertFalse(c.hosts)
        self.assertEqual(replacement.sent[0].command, runtime.ofproto_v1_3.OFPFC_DELETE)
        self.assertEqual(replacement.sent[0].match.get('eth_type'),0x0800)

    def test_host_move_changes_attachment_and_invalidates_cached_routes(self):
        c = controller(); connect(c,11); connect(c,22); add_link(c,11,22); settle(c)
        a,b = '00:01:02:03:04:05','00:01:02:03:04:06'
        c.learn_host(a,11,10); c.learn_host(b,22,10)
        c.arp_table = {'192.168.1.1':a,'192.168.1.2':b}
        c.install_dynamic_route(a,b)
        c.host_moved(SimpleNamespace(dst=SimpleNamespace(mac=a,port=c.datapaths[22].ports[11])))
        self.assertEqual(c.hosts[a],{'switch':22,'port':11})
        self.assertEqual(c.installed_paths[(a,b)],[22])

    def test_host_port_down_removes_host_arp_and_hold_down(self):
        c = controller(); connect(c,11); settle(c)
        mac='00:01:02:03:04:05';c.learn_host(mac,11,10)
        c.arp_table['192.168.1.1']=mac;c.last_reroute[(mac,mac)]=10
        c.port_changed(runtime.event.EventPortModify(port(11,10,live=False)))
        self.assertFalse(c.hosts);self.assertFalse(c.arp_table);self.assertFalse(c.last_reroute)
        self.assertNotIn(10,c.switch_ports[11])

    def test_capacity_keeps_ten_percent_elephant_rule_and_tx_utilization(self):
        c=controller(capacity=50);dp=connect(c,11);connect(c,22);add_link(c,11,22);settle(c)
        a,b='00:01:02:03:04:05','00:01:02:03:04:06'
        c.learn_host(a,11,10);c.learn_host(b,22,10)
        flow=SimpleNamespace(match={'eth_src':a,'eth_dst':b,'in_port':10},
                             duration_sec=0,duration_nsec=0,byte_count=0)
        for elapsed,count in [(0,0),(5,3750000),(10,7500000)]:
            flow.duration_sec=elapsed;flow.byte_count=count;c.update_flow_details(dp,[flow])
        self.assertTrue(c.flow_details[11][0]['elephant'])
        self.assertEqual(c.flow_details[11][0]['rate_mbps'],6)
        c.port_snapshot[(11,1)]=(0,0,time.monotonic()-5)
        c.port_stats_reply(SimpleNamespace(msg=SimpleNamespace(datapath=dp,body=[
            SimpleNamespace(port_no=1,rx_bytes=0,tx_bytes=31250000)])))
        record=c.bandwidth_data[(11,1)]
        self.assertEqual(record['capacity_mbps'],50)
        self.assertLess(time.monotonic()-record['sampled_at_monotonic'],.1)
        self.assertAlmostEqual(record['measurement_interval_seconds'],5,delta=.05)
        self.assertEqual(record['network_generation'],c.network_generation)
        self.assertEqual(record['topology_revision'],c.topology_revision)
        self.assertAlmostEqual(record['utilization_percent'],100,delta=.05)

    def test_disconnected_components_return_no_path(self):
        c=controller();connect(c,11);connect(c,22);settle(c)
        a,b='00:01:02:03:04:05','00:01:02:03:04:06'
        c.learn_host(a,11,10);c.learn_host(b,22,10)
        self.assertFalse(c.install_dynamic_route(a,b))
        self.assertFalse(c.installed_paths)

    def test_parallel_links_are_explicitly_unsupported(self):
        c=controller();connect(c,11);connect(c,22)
        add_link(c,11,22,1,1);add_link(c,11,22,2,2)
        self.assertEqual(c.graph[11][22]['ports'],{11:1,22:1})
        c.logger.warning.assert_called_once()

    def test_invalid_capacity_is_rejected(self):
        for value in (0,-1,float('nan'),float('inf')):
            with self.assertRaises(ValueError):controller(value)


if __name__=='__main__':
    unittest.main()
