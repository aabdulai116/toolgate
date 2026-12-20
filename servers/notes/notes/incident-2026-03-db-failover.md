# Incident: database failover in March

The primary database lost its disk and the replica took over after 4 minutes.
Writes failed during the failover. We added an alert on replication lag.
