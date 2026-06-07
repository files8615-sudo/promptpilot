---------------- MODULE active_active_consensus ----------------
EXTENDS Naturals, FiniteSets

VARIABLES
    nodeState,     \* Map of node -> local clock value
    crdtVal,       \* Map of node -> local CRDT value (monotonically increasing set)
    network,       \* Set of messages in transit
    quorumReached  \* Tracks which nodes have achieved a consensus quorum

vars == <<nodeState, crdtVal, network, quorumReached>>

Nodes == {"node1", "node2", "node3"}
Quorums == {{"node1", "node2"}, {"node2", "node3"}, {"node1", "node3"}}

TypeOK ==
    /\ nodeState \in [Nodes -> Nat]
    /\ crdtVal \in [Nodes -> SUBSET(Nat)]
    /\ network \in SUBSET([type : {"sync", "ack"}, src : Nodes, dest : Nodes, val : SUBSET(Nat), clock : Nat])
    /\ quorumReached \in SUBSET(Nodes)

Init ==
    /\ nodeState = [n \in Nodes -> 0]
    /\ crdtVal = [n \in Nodes -> {}]
    /\ network = {}
    /\ quorumReached = {}

LocalUpdate(n, val) ==
    /\ crdtVal' = [crdtVal EXCEPT ![n] = crdtVal[n] \cup {val}]
    /\ nodeState' = [nodeState EXCEPT ![n] = nodeState[n] + 1]
    /\ network' = network \cup {[type |-> "sync", src |-> n, dest |-> d, val |-> crdtVal[n] \cup {val}, clock |-> nodeState[n] + 1] : d \in Nodes \ {n}}
    /\ UNCHANGED <<quorumReached>>

ReceiveSync(n, msg) ==
    /\ msg \in network
    /\ msg.type = "sync"
    /\ msg.dest = n
    /\ crdtVal' = [crdtVal EXCEPT ![n] = crdtVal[n] \cup msg.val]
    /\ nodeState' = [nodeState EXCEPT ![n] = IF msg.clock > nodeState[n] THEN msg.clock ELSE nodeState[n]]
    /\ network' = (network \ {msg}) \cup {[type |-> "ack", src |-> n, dest |-> msg.src, val |-> {}, clock |-> nodeState'[n]]}
    /\ UNCHANGED <<quorumReached>>

ReceiveAck(n, msg) ==
    /\ msg \in network
    /\ msg.type = "ack"
    /\ msg.dest = n
    /\ quorumReached' = quorumReached \cup {n}
    /\ network' = network \ {msg}
    /\ UNCHANGED <<nodeState, crdtVal>>

Next ==
    \/ \E n \in Nodes, v \in Nat : LocalUpdate(n, v)
    \/ \E n \in Nodes, msg \in network : ReceiveSync(n, msg)
    \/ \E n \in Nodes, msg \in network : ReceiveAck(n, msg)

\* Safety Invariant: Convergence
\* If all messages are processed, all nodes must eventually converge to the same state.
Convergence ==
    \forall n1, n2 \in Nodes :
        (network = {}) => (crdtVal[n1] = crdtVal[n2])

\* Monotonicity Invariant: CRDT states can only grow
Monotonicity ==
    [][\forall n \in Nodes : crdtVal[n] \subseteq crdtVal'[n]]_vars

================================================================
