"""Replay a delayed LLDP checker against the installed discovery implementation."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from check_lifecycle import runtime

ROOT=Path(__file__).resolve().parents[1]


class DiscoveryPauseChecks(unittest.TestCase):
    def replay(self,patched=True,answers='all',schedule=(5,18),refresh_at_five=True,shutdown=False):
        clock=SimpleNamespace(now=0.)
        fake_time=SimpleNamespace(monotonic=lambda:clock.now)
        sw=runtime.switches
        events=[];sleeps=[]
        with patch.object(sw,'time',SimpleNamespace(time=lambda:clock.now)),patch.object(runtime,'time',fake_time):
            def port(dpid,number):
                desc=SimpleNamespace(port_no=number,hw_addr='02:00:00:00:%02x:%02x'%(dpid,number),
                                     name=b'test',config=0,state=0)
                return sw.Port(dpid,runtime.ofproto_v1_3,desc)
            a,b,c,d=port(1,1),port(9,1),port(9,2),port(2,1)
            links=sw.LinkState();ports=sw.PortDataState()
            for p in (a,b,c,d):ports.add_port(p,b'')
            for src,dst in ((a,b),(b,a),(c,d),(d,c)):links.update_link(src,dst)
            disc=SimpleNamespace(is_active=True,links=links,ports=ports,LINK_TIMEOUT=10.,
                                 TIMEOUT_CHECK_PERIOD=5.,LLDP_SEND_PERIOD_PER_PORT=.9,
                                 LLDP_SEND_GUARD=.01,logger=Mock(),lldp_event=Mock())
            disc.send_event_to_observers=lambda event:events.append((clock.now,event.link))
            timings=iter(schedule)
            def wait(timeout=None):
                try:clock.now=float(next(timings))
                except StopIteration:disc.is_active=False;return
                if clock.now==5 and refresh_at_five:
                    for link in list(links):links.update_link(link.src,link.dst)
            disc.link_event=SimpleNamespace(clear=Mock(),wait=wait)
            def sleep(seconds):
                sleeps.append(seconds);clock.now+=seconds/2
                if shutdown:disc.is_active=False
                if answers=='port_down':sw.Switches._link_down(disc,a)
                for link in list(links):
                    if answers in ('all','port_down') or answers=='partial' and {link.src.dpid,link.dst.dpid}=={1,9}:
                        links.update_link(link.src,link.dst)
                clock.now+=seconds/2
            fake_hub=SimpleNamespace(sleep=sleep)
            if patched:
                fn=runtime._link_loop_with_revalidation
                with patch.object(runtime,'hub',fake_hub):fn(disc)
            else:
                tree=ast.parse((ROOT/'experiments/fixtures/osken-switches-runtime-20261126.txt').read_text())
                cls=next(n for n in tree.body if isinstance(n,ast.ClassDef)and n.name=='Switches')
                node=next(n for n in cls.body if isinstance(n,ast.FunctionDef)and n.name=='link_loop')
                scope=dict(time=SimpleNamespace(time=lambda:clock.now),event=runtime.event,Link=sw.Link,hub=fake_hub)
                exec(compile(ast.Module(body=[node],type_ignores=[]),'installed_link_loop','exec'),scope)
                scope['link_loop'](disc)
        return disc,events,sleeps

    def test_original_expires_healthy_links_after_pause_but_revalidation_keeps_replies(self):
        original,old_events,_=self.replay(patched=False)
        self.assertEqual(len(old_events),4);self.assertFalse(original.links)
        guarded,events,sleeps=self.replay()
        self.assertFalse(events);self.assertEqual(len(guarded.links),4)
        self.assertEqual(guarded.LINK_TIMEOUT,10)
        self.assertTrue(0<sleeps[0]<=2)
        self.assertEqual(guarded.scheduler_gap_count,1)
        self.assertEqual(guarded.last_scheduler_gap['gap_seconds'],13)

    def test_only_links_that_reply_are_kept_after_pause(self):
        disc,events,_=self.replay(answers='partial')
        self.assertEqual(len(disc.links),2)
        self.assertEqual({(e.src.dpid,e.dst.dpid)for _,e in events},{(9,2),(2,9)})
        self.assertEqual({(e.src.dpid,e.dst.dpid)for e in disc.links},{(1,9),(9,1)})

    def test_no_reply_after_pause_still_expires_links(self):
        disc,events,_=self.replay(answers='none')
        self.assertEqual(len(events),4);self.assertFalse(disc.links)
        self.assertEqual(disc.LINK_TIMEOUT,10)

    def test_regular_scheduler_retains_original_timeout_without_extra_grace(self):
        for patched in (False,True):
            disc,events,sleeps=self.replay(patched=patched,answers='none',schedule=(5,10,15),refresh_at_five=False)
            self.assertEqual([t for t,_ in events],[15]*4)
            self.assertFalse(disc.links);self.assertFalse(sleeps)

    def test_port_down_is_processed_during_revalidation_not_delayed_until_expiry(self):
        disc,events,sleeps=self.replay(answers='port_down')
        removed=[(t,e)for t,e in events if {e.src.dpid,e.dst.dpid}=={1,9}]
        self.assertEqual(len(removed),2)
        self.assertLess(removed[0][0],18+sleeps[0])
        self.assertEqual(len(disc.links),2)

    def test_shutdown_during_revalidation_exits_without_expiration_work(self):
        disc,events,_=self.replay(shutdown=True)
        self.assertFalse(disc.is_active);self.assertFalse(events)


if __name__=='__main__':unittest.main()
