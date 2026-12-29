// NetworkStackSimulator.cs - Mô phỏng Network Stack cho MiniOS v4.4
// Compile: csc NetworkStackSimulator.cs
// hoặc: dotnet run NetworkStackSimulator.cs

using System;
using System.Collections.Generic;
using System.Text;
using System.Linq;
using System.Threading;

namespace MiniOS.Network
{
    // Ethernet Frame
    public class EthernetFrame
    {
        public byte[] DestinationMAC { get; set; }
        public byte[] SourceMAC { get; set; }
        public ushort EtherType { get; set; }
        public byte[] Payload { get; set; }
        
        public EthernetFrame()
        {
            DestinationMAC = new byte[6];
            SourceMAC = new byte[6];
            Payload = new byte[0];
        }
        
        public static string MACToString(byte[] mac)
        {
            return string.Join(":", mac.Select(b => b.ToString("X2")));
        }
        
        public override string ToString()
        {
            return $"ETH: {MACToString(SourceMAC)} -> {MACToString(DestinationMAC)} Type: 0x{EtherType:X4}";
        }
    }
    
    // IP Packet (RFC 791 + RFC 1071 16-bit Header Checksum)
    public class IPPacket
    {
        public byte Version { get; set; }
        public byte HeaderLength { get; set; }
        public byte TTL { get; set; }
        public byte Protocol { get; set; }
        public ushort Checksum { get; set; }
        public uint SourceIP { get; set; }
        public uint DestinationIP { get; set; }
        public byte[] Payload { get; set; }

        public IPPacket()
        {
            Version = 4;
            HeaderLength = 20;
            TTL = 64;
            Payload = new byte[0];
        }

        public ushort ComputeChecksum()
        {
            ushort totalLen = (ushort)(HeaderLength + (Payload != null ? Payload.Length : 0));
            uint sum = 0;
            ushort[] words = new ushort[]
            {
                (ushort)(((Version & 0x0F) << 12) | (((HeaderLength / 4) & 0x0F) << 8)),
                totalLen,
                0,
                0,
                (ushort)((TTL << 8) | Protocol),
                0,
                (ushort)((SourceIP >> 16) & 0xFFFF),
                (ushort)(SourceIP & 0xFFFF),
                (ushort)((DestinationIP >> 16) & 0xFFFF),
                (ushort)(DestinationIP & 0xFFFF)
            };

            foreach (ushort w in words)
                sum += w;
            while ((sum >> 16) != 0)
                sum = (sum & 0xFFFF) + (sum >> 16);

            Checksum = (ushort)(~sum & 0xFFFF);
            return Checksum;
        }

        public bool VerifyChecksum()
        {
            ushort saved = Checksum;
            ushort computed = ComputeChecksum();
            Checksum = saved;
            return saved == computed;
        }

        public static string IPToString(uint ip)
        {
            return $"{(ip >> 24) & 0xFF}.{(ip >> 16) & 0xFF}.{(ip >> 8) & 0xFF}.{ip & 0xFF}";
        }

        public override string ToString()
        {
            return $"IP: {IPToString(SourceIP)} -> {IPToString(DestinationIP)} Proto: {Protocol} TTL: {TTL} Csum: 0x{Checksum:X4}";
        }
    }

    // Routing Table Entry for Longest-Prefix Match (LPM)
    public class RouteEntry
    {
        public uint Destination { get; set; }
        public uint Netmask { get; set; }
        public uint Gateway { get; set; }
        public string InterfaceName { get; set; }
        public int PrefixLength { get; set; }

        public RouteEntry(uint destination, uint netmask, uint gateway, string interfaceName)
        {
            Destination = destination & netmask;
            Netmask = netmask;
            Gateway = gateway;
            InterfaceName = interfaceName;
            PrefixLength = CountPrefixBits(netmask);
        }

        private static int CountPrefixBits(uint mask)
        {
            int count = 0;
            while (mask != 0)
            {
                count += (int)(mask & 1);
                mask >>= 1;
            }
            return count;
        }
    }
    
    // TCP Segment
    public class TCPSegment
    {
        public ushort SourcePort { get; set; }
        public ushort DestinationPort { get; set; }
        public uint SequenceNumber { get; set; }
        public uint AcknowledgmentNumber { get; set; }
        public byte Flags { get; set; }
        public ushort WindowSize { get; set; }
        public byte[] Data { get; set; }
        
        // TCP Flags
        public const byte FIN = 0x01;
        public const byte SYN = 0x02;
        public const byte RST = 0x04;
        public const byte PSH = 0x08;
        public const byte ACK = 0x10;
        
        public TCPSegment()
        {
            WindowSize = 65535;
            Data = new byte[0];
        }
        
        public override string ToString()
        {
            string flags = "";
            if ((Flags & SYN) != 0) flags += "SYN ";
            if ((Flags & ACK) != 0) flags += "ACK ";
            if ((Flags & FIN) != 0) flags += "FIN ";
            if ((Flags & PSH) != 0) flags += "PSH ";
            if ((Flags & RST) != 0) flags += "RST ";
            
            return $"TCP: {SourcePort} -> {DestinationPort} [{flags.TrimEnd()}] Seq: {SequenceNumber}";
        }
    }
    
    // Socket
    public class Socket
    {
        public int SocketID { get; set; }
        public uint LocalIP { get; set; }
        public ushort LocalPort { get; set; }
        public uint RemoteIP { get; set; }
        public ushort RemotePort { get; set; }
        public string State { get; set; }
        public uint SequenceNumber { get; set; }
        public uint AckNumber { get; set; }
        
        public Socket(int id)
        {
            SocketID = id;
            State = "CLOSED";
        }
        
        public override string ToString()
        {
            return $"Socket {SocketID}: {IPPacket.IPToString(LocalIP)}:{LocalPort} -> " +
                   $"{IPPacket.IPToString(RemoteIP)}:{RemotePort} [{State}]";
        }
    }
    
    // Network Interface
    public class NetworkInterface
    {
        public string Name { get; set; }
        public byte[] MACAddress { get; set; }
        public uint IPAddress { get; set; }
        public uint SubnetMask { get; set; }
        public uint Gateway { get; set; }
        public bool IsUp { get; set; }
        
        private Queue<EthernetFrame> rxQueue;
        private Queue<EthernetFrame> txQueue;
        private static readonly Random macRng = new Random();
        
        public NetworkInterface(string name)
        {
            Name = name;
            MACAddress = new byte[6];
            rxQueue = new Queue<EthernetFrame>();
            txQueue = new Queue<EthernetFrame>();
            IsUp = false;
            
            // Generate locally administered unicast MAC using shared RNG
            lock (macRng)
            {
                macRng.NextBytes(MACAddress);
            }
            MACAddress[0] = (byte)((MACAddress[0] & 0xFE) | 0x02); // Local MAC
        }
        
        public void BringUp()
        {
            IsUp = true;
            Console.WriteLine($"[NET] Interface {Name} is UP");
        }
        
        public void BringDown()
        {
            IsUp = false;
            Console.WriteLine($"[NET] Interface {Name} is DOWN");
        }
        
        public void SendFrame(EthernetFrame frame)
        {
            if (!IsUp) return;
            txQueue.Enqueue(frame);
        }
        
        public EthernetFrame ReceiveFrame()
        {
            if (rxQueue.Count > 0)
                return rxQueue.Dequeue();
            return null;
        }
        
        public void SimulateReceive(EthernetFrame frame)
        {
            if (IsUp)
                rxQueue.Enqueue(frame);
        }
        
        public override string ToString()
        {
            string status = IsUp ? "UP" : "DOWN";
            return $"{Name}: MAC: {EthernetFrame.MACToString(MACAddress)} " +
                   $"IP: {IPPacket.IPToString(IPAddress)}/{IPPacket.IPToString(SubnetMask)} [{status}]";
        }
    }
    
    // Network Stack
    public class NetworkStack
    {
        private List<NetworkInterface> interfaces;
        private List<Socket> sockets;
        private int nextSocketID;
        private Dictionary<ushort, Socket> portBindings;
        private List<RouteEntry> routingTable;
        
        public NetworkStack()
        {
            interfaces = new List<NetworkInterface>();
            sockets = new List<Socket>();
            nextSocketID = 1;
            portBindings = new Dictionary<ushort, Socket>();
            routingTable = new List<RouteEntry>();
        }
        
        public NetworkInterface CreateInterface(string name)
        {
            var iface = new NetworkInterface(name);
            interfaces.Add(iface);
            return iface;
        }
        
        public Socket CreateSocket()
        {
            var socket = new Socket(nextSocketID++);
            sockets.Add(socket);
            return socket;
        }
        
        public void AddRoute(uint destination, uint netmask, uint gateway, string interfaceName)
        {
            routingTable.Add(new RouteEntry(destination, netmask, gateway, interfaceName));
            routingTable.Sort((a, b) => b.PrefixLength.CompareTo(a.PrefixLength));
        }

        public RouteEntry LookupRoute(uint destinationIP)
        {
            RouteEntry best = null;
            foreach (var entry in routingTable)
            {
                if ((destinationIP & entry.Netmask) == entry.Destination)
                {
                    if (best == null || entry.PrefixLength > best.PrefixLength)
                        best = entry;
                }
            }
            if (best != null) return best;

            foreach (var iface in interfaces)
            {
                if (!iface.IsUp) continue;
                var candidate = new RouteEntry(iface.IPAddress & iface.SubnetMask, iface.SubnetMask, iface.Gateway, iface.Name);
                if ((destinationIP & candidate.Netmask) == candidate.Destination)
                {
                    if (best == null || candidate.PrefixLength > best.PrefixLength)
                        best = candidate;
                }
            }
            return best;
        }

        public int InterfaceCount => interfaces.Count;
        public int SocketCount => sockets.Count;

        private ushort nextEphemeralPort = 49152;

        private ushort AllocateEphemeralPort()
        {
            for (int attempts = 0; attempts < 16384; attempts++)
            {
                ushort candidate = nextEphemeralPort;
                nextEphemeralPort = (nextEphemeralPort == 65535) ? (ushort)49152 : (ushort)(nextEphemeralPort + 1);
                if (!portBindings.ContainsKey(candidate))
                    return candidate;
            }
            return 0;
        }

        public bool BindSocket(Socket socket, uint ip, ushort port)
        {
            if (socket == null || port == 0 || portBindings.ContainsKey(port))
                return false;
            if (socket.LocalPort != 0 && portBindings.TryGetValue(socket.LocalPort, out var existing) && ReferenceEquals(existing, socket))
                portBindings.Remove(socket.LocalPort);
            
            socket.LocalIP = ip;
            socket.LocalPort = port;
            portBindings[port] = socket;
            socket.State = "BOUND";
            return true;
        }
        
        public bool ConnectSocket(Socket socket, uint remoteIP, ushort remotePort)
        {
            if (socket == null || remotePort == 0 || socket.State == "ESTABLISHED" || socket.State == "SYN_SENT")
                return false;

            if (socket.LocalPort == 0)
            {
                ushort ephemeral = AllocateEphemeralPort();
                if (ephemeral == 0)
                    return false;
                socket.LocalPort = ephemeral;
                portBindings[ephemeral] = socket;
            }

            socket.RemoteIP = remoteIP;
            socket.RemotePort = remotePort;
            socket.State = "SYN_SENT";
            
            // Simulate TCP handshake
            SimulateTCPHandshake(socket);
            
            return true;
        }
        
        public int PacketsSent { get; private set; }
        public int PacketsReceived { get; private set; }
        public long BytesSent { get; private set; }

        private static readonly Random rng = new Random();

        private void SimulateTCPHandshake(Socket socket)
        {
            Console.WriteLine($"[TCP] Starting handshake for socket {socket.SocketID}");
            
            uint clientIsn = (uint)rng.Next(1000, int.MaxValue);
            uint serverIsn = (uint)rng.Next(1000, int.MaxValue);

            // SYN
            var syn = new TCPSegment
            {
                SourcePort = socket.LocalPort,
                DestinationPort = socket.RemotePort,
                Flags = TCPSegment.SYN,
                SequenceNumber = clientIsn
            };
            PacketsSent++;
            Console.WriteLine($"[TCP] Sent: {syn}");
            
            
            // SYN-ACK (simulated from remote peer)
            var synAck = new TCPSegment
            {
                SourcePort = socket.RemotePort,
                DestinationPort = socket.LocalPort,
                Flags = TCPSegment.SYN | TCPSegment.ACK,
                SequenceNumber = serverIsn,
                AcknowledgmentNumber = clientIsn + 1
            };
            PacketsReceived++;
            Console.WriteLine($"[TCP] Received: {synAck}");
            
            
            // ACK
            socket.SequenceNumber = clientIsn + 1;
            socket.AckNumber = serverIsn + 1;
            var ack = new TCPSegment
            {
                SourcePort = socket.LocalPort,
                DestinationPort = socket.RemotePort,
                Flags = TCPSegment.ACK,
                SequenceNumber = socket.SequenceNumber,
                AcknowledgmentNumber = socket.AckNumber
            };
            PacketsSent++;
            Console.WriteLine($"[TCP] Sent: {ack}");
            
            socket.State = "ESTABLISHED";
            Console.WriteLine($"[TCP] Connection established for socket {socket.SocketID}");
        }
        
        public void SendData(Socket socket, byte[] data)
        {
            if (socket == null || data == null) return;
            if (socket.State != "ESTABLISHED")
            {
                Console.WriteLine($"[TCP] Socket {socket.SocketID} not connected");
                return;
            }
            
            var segment = new TCPSegment
            {
                SourcePort = socket.LocalPort,
                DestinationPort = socket.RemotePort,
                Flags = TCPSegment.PSH | TCPSegment.ACK,
                SequenceNumber = socket.SequenceNumber,
                AcknowledgmentNumber = socket.AckNumber,
                Data = data
            };
            socket.SequenceNumber += (uint)data.Length;
            PacketsSent++;
            BytesSent += data.Length;
            
            Console.WriteLine($"[TCP] Sending {data.Length} bytes: {segment}");
        }
        
        public void CloseSocket(Socket socket)
        {
            if (socket == null || socket.State == "CLOSED") return;

            // Standard 4-way TCP teardown: ESTABLISHED -> FIN_WAIT_1 -> FIN_WAIT_2 -> TIME_WAIT -> CLOSED
            socket.State = "FIN_WAIT_1";
            var fin = new TCPSegment
            {
                SourcePort = socket.LocalPort,
                DestinationPort = socket.RemotePort,
                Flags = TCPSegment.FIN | TCPSegment.ACK,
                SequenceNumber = socket.SequenceNumber,
                AcknowledgmentNumber = socket.AckNumber
            };
            socket.SequenceNumber += 1;
            PacketsSent++;
            Console.WriteLine($"[TCP] [{socket.State}] Sent FIN: {fin}");

            var peerAck = new TCPSegment
            {
                SourcePort = socket.RemotePort,
                DestinationPort = socket.LocalPort,
                Flags = TCPSegment.ACK,
                SequenceNumber = socket.AckNumber,
                AcknowledgmentNumber = socket.SequenceNumber
            };
            PacketsReceived++;
            socket.State = "FIN_WAIT_2";
            Console.WriteLine($"[TCP] [{socket.State}] Received ACK: {peerAck}");

            var peerFin = new TCPSegment
            {
                SourcePort = socket.RemotePort,
                DestinationPort = socket.LocalPort,
                Flags = TCPSegment.FIN | TCPSegment.ACK,
                SequenceNumber = socket.AckNumber,
                AcknowledgmentNumber = socket.SequenceNumber
            };
            socket.AckNumber += 1;
            PacketsReceived++;
            socket.State = "TIME_WAIT";
            Console.WriteLine($"[TCP] [{socket.State}] Received FIN: {peerFin}");

            var finalAck = new TCPSegment
            {
                SourcePort = socket.LocalPort,
                DestinationPort = socket.RemotePort,
                Flags = TCPSegment.ACK,
                SequenceNumber = socket.SequenceNumber,
                AcknowledgmentNumber = socket.AckNumber
            };
            PacketsSent++;
            Console.WriteLine($"[TCP] Sent final ACK: {finalAck}");

            socket.State = "CLOSED";
            Console.WriteLine($"[TCP] Socket {socket.SocketID} state -> CLOSED");

            if (socket.LocalPort != 0 && portBindings.TryGetValue(socket.LocalPort, out var bound) && ReferenceEquals(bound, socket))
                portBindings.Remove(socket.LocalPort);
        }
        
        public void DisplayInterfaces()
        {
            Console.WriteLine("\n=== Network Interfaces ===");
            foreach (var iface in interfaces)
            {
                Console.WriteLine(iface);
            }
        }
        
        public void DisplaySockets()
        {
            Console.WriteLine("\n=== Active Sockets ===");
            foreach (var socket in sockets)
            {
                Console.WriteLine(socket);
            }
        }
        
        public void DisplayRouting()
        {
            Console.WriteLine("\n=== Routing Table ===");
            Console.WriteLine("Destination     Gateway         Netmask         Interface");
            Console.WriteLine("---------------------------------------------------------------");
            
            foreach (var iface in interfaces)
            {
                if (iface.IsUp)
                {
                    Console.WriteLine($"{IPPacket.IPToString(iface.IPAddress & iface.SubnetMask),-15} " +
                                    $"{IPPacket.IPToString(iface.Gateway),-15} " +
                                    $"{IPPacket.IPToString(iface.SubnetMask),-15} {iface.Name}");
                }
            }
        }
    }
    
    // Main Program
    class Program
    {
        static uint ParseIP(string ip)
        {
            if (string.IsNullOrWhiteSpace(ip))
                throw new ArgumentException("IP address cannot be empty.");
            var parts = ip.Trim().Split('.');
            if (parts.Length != 4)
                throw new ArgumentException($"Invalid IPv4 address: {ip}");
            uint result = 0;
            for (int i = 0; i < 4; i++)
            {
                if (!byte.TryParse(parts[i], out byte octet))
                    throw new ArgumentException($"Invalid IPv4 octet '{parts[i]}' in {ip}");
                result = (result << 8) | octet;
            }
            return result;
        }
        
        static void Main(string[] args)
        {
            Console.WriteLine("╔════════════════════════════════════════════════════════════╗");
            Console.WriteLine("║       MiniOS Network Stack Simulator v4.4                  ║");
            Console.WriteLine("╚════════════════════════════════════════════════════════════╝");
            Console.WriteLine();
            
            var netStack = new NetworkStack();
            
            // Create and configure network interface
            Console.WriteLine("[NET] Initializing network stack...");
            var eth0 = netStack.CreateInterface("eth0");
            eth0.IPAddress = ParseIP("192.168.1.100");
            eth0.SubnetMask = ParseIP("255.255.255.0");
            eth0.Gateway = ParseIP("192.168.1.1");
            eth0.BringUp();
            
            netStack.DisplayInterfaces();
            netStack.DisplayRouting();
            
            // Create and test socket
            Console.WriteLine("\n[NET] Creating socket...");
            var socket = netStack.CreateSocket();
            
            Console.WriteLine("[NET] Binding socket to 192.168.1.100:8080");
            netStack.BindSocket(socket, eth0.IPAddress, 8080);
            
            Console.WriteLine("\n[NET] Connecting to 192.168.1.50:80");
            netStack.ConnectSocket(socket, ParseIP("192.168.1.50"), 80);
            
            netStack.DisplaySockets();
            
            // Send data
            Console.WriteLine("\n[NET] Sending HTTP request...");
            string httpRequest = "GET / HTTP/1.1\r\nHost: example.com\r\n\r\n";
            netStack.SendData(socket, Encoding.ASCII.GetBytes(httpRequest));
            
            Thread.Sleep(100);
            
            // Close socket
            Console.WriteLine("\n[NET] Closing socket...");
            netStack.CloseSocket(socket);
            
            netStack.DisplaySockets();
            
            // Statistics
            Console.WriteLine("\n=== Network Statistics ===");
            Console.WriteLine($"Total Interfaces: {netStack.InterfaceCount}");
            Console.WriteLine($"Total Sockets: {netStack.SocketCount}");
            Console.WriteLine($"Packets Sent: {netStack.PacketsSent} ({netStack.BytesSent} payload bytes)");
            Console.WriteLine($"Packets Received: {netStack.PacketsReceived}");
            
            Console.WriteLine("\n[NET] Network stack demonstration complete!");
        }
    }
}
