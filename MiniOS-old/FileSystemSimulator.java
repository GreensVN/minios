// FileSystemSimulator.java - Enhanced Filesystem cho MiniOS v4.4
// Compile: javac FileSystemSimulator.java
// Run: java FileSystemSimulator

import java.util.*;
import java.util.concurrent.locks.ReentrantReadWriteLock;
import java.security.MessageDigest;
import java.text.SimpleDateFormat;

// ========== Inode Structure ==========
class Inode {
    private int inodeNumber;
    private String fileName;
    private int fileSize;
    private long createdTime;
    private long modifiedTime;
    private long accessedTime;
    private boolean isDirectory;
    private int permissions;
    private int uid;
    private int gid;
    private int linkCount;
    public static final int DIRECT_BLOCK_LIMIT = 12;
    private List<Integer> dataBlocks;
    private int indirectBlock;
    private List<Integer> indirectDataBlocks;
    private int parentInode;
    private String checksum;
    
    public Inode(int inodeNumber, String fileName, boolean isDirectory, int parentInode) {
        this.inodeNumber = inodeNumber;
        this.fileName = fileName;
        this.fileSize = 0;
        this.createdTime = System.currentTimeMillis();
        this.modifiedTime = this.createdTime;
        this.accessedTime = this.createdTime;
        this.isDirectory = isDirectory;
        this.permissions = isDirectory ? 0755 : 0644;
        this.uid = 0;
        this.gid = 0;
        this.linkCount = 1;
        this.dataBlocks = new ArrayList<>();
        this.indirectBlock = -1;
        this.indirectDataBlocks = new ArrayList<>();
        this.parentInode = parentInode;
        this.checksum = "";
    }
    
    // Getters
    public int getInodeNumber() { return inodeNumber; }
    public String getFileName() { return fileName; }
    public int getFileSize() { return fileSize; }
    public long getCreatedTime() { return createdTime; }
    public long getModifiedTime() { return modifiedTime; }
    public long getAccessedTime() { return accessedTime; }
    public boolean isDirectory() { return isDirectory; }
    public int getPermissions() { return permissions; }
    public int getUid() { return uid; }
    public int getGid() { return gid; }
    public int getLinkCount() { return linkCount; }
    public List<Integer> getDataBlocks() {
        if (indirectDataBlocks.isEmpty()) {
            return dataBlocks;
        }
        List<Integer> all = new ArrayList<>(dataBlocks.size() + indirectDataBlocks.size());
        all.addAll(dataBlocks);
        all.addAll(indirectDataBlocks);
        return all;
    }
    public List<Integer> getDirectBlocks() { return dataBlocks; }
    public int getIndirectBlock() { return indirectBlock; }
    public List<Integer> getIndirectDataBlocks() { return indirectDataBlocks; }
    public void setBlocks(List<Integer> direct, int indirectPtr, List<Integer> indirect) {
        this.dataBlocks = new ArrayList<>(direct);
        this.indirectBlock = indirectPtr;
        this.indirectDataBlocks = new ArrayList<>(indirect);
    }
    public void clearAllBlocks() {
        this.dataBlocks.clear();
        this.indirectBlock = -1;
        this.indirectDataBlocks.clear();
    }
    public int getParentInode() { return parentInode; }
    public String getChecksum() { return checksum; }
    
    // Setters
    public void setFileSize(int size) { this.fileSize = size; }
    public void setPermissions(int perms) { this.permissions = perms; }
    public void setChecksum(String sum) { this.checksum = sum; }
    public void setParentInode(int parent) { this.parentInode = parent; }
    public void incrementLinkCount() { linkCount++; }
    public void decrementLinkCount() { linkCount--; }
    
    public void addDataBlock(int blockNumber) {
        dataBlocks.add(blockNumber);
    }
    
    public void updateAccessTime() {
        this.accessedTime = System.currentTimeMillis();
    }
    
    public void updateModifiedTime() {
        this.modifiedTime = System.currentTimeMillis();
        this.accessedTime = this.modifiedTime;
    }
    
    public String getPermissionString() {
        char[] perms = new char[10];
        perms[0] = isDirectory ? 'd' : '-';
        
        int p = permissions;
        perms[1] = (p & 0400) != 0 ? 'r' : '-';
        perms[2] = (p & 0200) != 0 ? 'w' : '-';
        perms[3] = (p & 0100) != 0 ? 'x' : '-';
        perms[4] = (p & 0040) != 0 ? 'r' : '-';
        perms[5] = (p & 0020) != 0 ? 'w' : '-';
        perms[6] = (p & 0010) != 0 ? 'x' : '-';
        perms[7] = (p & 0004) != 0 ? 'r' : '-';
        perms[8] = (p & 0002) != 0 ? 'w' : '-';
        perms[9] = (p & 0001) != 0 ? 'x' : '-';
        
        return new String(perms);
    }
    
    @Override
    public String toString() {
        SimpleDateFormat sdf = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss");
        return String.format("%s %3d %4d %4d %8d %s %s",
            getPermissionString(),
            linkCount,
            uid,
            gid,
            fileSize,
            sdf.format(new Date(modifiedTime)),
            fileName);
    }
}

// ========== Data Block ==========
class DataBlock {
    private int blockNumber;
    private byte[] data;
    private static final int BLOCK_SIZE = 4096;
    private boolean dirty;
    
    public DataBlock(int blockNumber) {
        this.blockNumber = blockNumber;
        this.data = new byte[BLOCK_SIZE];
        this.dirty = false;
    }
    
    public int getBlockNumber() { return blockNumber; }
    public byte[] getData() { return data; }
    public boolean isDirty() { return dirty; }
    
    public void writeData(byte[] src, int srcOffset, int length) {
        if (src == null || srcOffset < 0 || length <= 0 || srcOffset >= src.length) {
            return;
        }
        int toCopy = Math.min(Math.min(length, BLOCK_SIZE), src.length - srcOffset);
        System.arraycopy(src, srcOffset, data, 0, toCopy);
        dirty = true;
    }
    
    public void readData(byte[] dest, int destOffset, int length) {
        if (dest == null || destOffset < 0 || length <= 0 || destOffset >= dest.length) {
            return;
        }
        int toCopy = Math.min(Math.min(length, BLOCK_SIZE), dest.length - destOffset);
        System.arraycopy(data, 0, dest, destOffset, toCopy);
    }
    
    public void clear() {
        Arrays.fill(data, (byte)0);
        dirty = true;
    }
    
    public void sync() {
        dirty = false;
    }
}

// ========== Directory Entry ==========
class DirectoryEntry {
    private String name;
    private int inodeNumber;
    private byte fileType;
    
    public DirectoryEntry(String name, int inodeNumber, boolean isDir) {
        this.name = name;
        this.inodeNumber = inodeNumber;
        this.fileType = (byte)(isDir ? 1 : 0);
    }
    
    public String getName() { return name; }
    public int getInodeNumber() { return inodeNumber; }
    public boolean isDirectory() { return fileType == 1; }
}

// ========== Superblock ==========
class Superblock {
    private int totalInodes;
    private int totalBlocks;
    private int freeInodes;
    private int freeBlocks;
    private int blockSize;
    private long creationTime;
    private long lastMountTime;
    private int mountCount;
    private String fsLabel;
    
    public Superblock(int totalInodes, int totalBlocks, int blockSize) {
        this.totalInodes = totalInodes;
        this.totalBlocks = totalBlocks;
        this.freeInodes = totalInodes;
        this.freeBlocks = totalBlocks;
        this.blockSize = blockSize;
        this.creationTime = System.currentTimeMillis();
        this.lastMountTime = creationTime;
        this.mountCount = 0;
        this.fsLabel = "MiniOS-FS";
    }
    
    public void allocateInode() { freeInodes--; }
    public void freeInode() { freeInodes++; }
    public void allocateBlock() { freeBlocks--; }
    public void freeBlock() { freeBlocks++; }
    public void mount() { 
        lastMountTime = System.currentTimeMillis();
        mountCount++;
    }
    
    public int getTotalInodes() { return totalInodes; }
    public int getTotalBlocks() { return totalBlocks; }
    public int getFreeInodes() { return freeInodes; }
    public int getFreeBlocks() { return freeBlocks; }
    public int getBlockSize() { return blockSize; }
    
    @Override
    public String toString() {
        return String.format(
            "Filesystem: %s\n" +
            "Total Inodes: %d (Free: %d)\n" +
            "Total Blocks: %d (Free: %d)\n" +
            "Block Size: %d bytes\n" +
            "Mount Count: %d",
            fsLabel, totalInodes, freeInodes, totalBlocks, freeBlocks, blockSize, mountCount
        );
    }
}

// ========== Main FileSystem ==========
public class FileSystemSimulator {
    private Map<Integer, Inode> inodeTable;
    private Map<Integer, DataBlock> dataBlocks;
    private Map<Integer, List<DirectoryEntry>> directories;
    private Superblock superblock;
    private int nextInodeNumber;
    private int nextBlockNumber;
    private Deque<Integer> freeInodeList;
    private Deque<Integer> freeBlockList;
    private int currentDirectory;
    private Set<Integer> openFiles;
    private final ReentrantReadWriteLock rwLock = new ReentrantReadWriteLock();
    
    private static final int MAX_INODES = 2048;
    private static final int MAX_BLOCKS = 16384;
    private static final int BLOCK_SIZE = 4096;
    
    public FileSystemSimulator() {
        inodeTable = new HashMap<>();
        dataBlocks = new HashMap<>();
        directories = new HashMap<>();
        superblock = new Superblock(MAX_INODES, MAX_BLOCKS, BLOCK_SIZE);
        nextInodeNumber = 0;
        nextBlockNumber = 0;
        freeInodeList = new ArrayDeque<>();
        freeBlockList = new ArrayDeque<>();
        currentDirectory = 0;
        openFiles = new HashSet<>();
        
        superblock.mount();
        createDirectory("/", -1);
    }
    
    private int allocInodeNumber() {
        if (!freeInodeList.isEmpty()) {
            return freeInodeList.pop();
        }
        if (nextInodeNumber >= MAX_INODES) {
            return -1;
        }
        return nextInodeNumber++;
    }

    private int allocBlockNumber() {
        if (!freeBlockList.isEmpty()) {
            return freeBlockList.pop();
        }
        if (nextBlockNumber >= MAX_BLOCKS) {
            return -1;
        }
        return nextBlockNumber++;
    }

    private boolean hasDuplicateEntry(int parentInode, String name) {
        List<DirectoryEntry> parentDir = directories.get(parentInode);
        if (parentDir == null) return false;
        for (DirectoryEntry entry : parentDir) {
            if (entry.getName().equals(name)) return true;
        }
        return false;
    }

    private boolean isValidEntryName(String name, boolean allowRoot) {
        if (name == null || name.isEmpty()) return false;
        if (allowRoot && "/".equals(name)) return true;
        return !name.contains("/") && !".".equals(name) && !"..".equals(name);
    }

    public int createDirectory(String name, int parentInode) {
        if (!isValidEntryName(name, parentInode < 0)) {
            System.err.println("Invalid directory name: " + name);
            return -1;
        }
        if (parentInode >= 0 && !directories.containsKey(parentInode)) {
            System.err.println("Parent directory does not exist: " + parentInode);
            return -1;
        }
        if (parentInode >= 0 && hasDuplicateEntry(parentInode, name)) {
            System.err.println("Directory already exists: " + name);
            return -1;
        }
        int ino = allocInodeNumber();
        if (ino < 0) {
            System.err.println("Out of inodes!");
            return -1;
        }
        
        Inode inode = new Inode(ino, name, true, parentInode);
        inodeTable.put(ino, inode);
        directories.put(ino, new ArrayList<>());
        
        if (parentInode >= 0) {
            List<DirectoryEntry> parentDir = directories.get(parentInode);
            if (parentDir != null) {
                parentDir.add(new DirectoryEntry(name, ino, true));
                inodeTable.get(parentInode).updateModifiedTime();
            }
        }
        
        superblock.allocateInode();
        return ino;
    }
    
    public int createFile(String name, int parentInode) {
        if (!isValidEntryName(name, false)) {
            System.err.println("Invalid file name: " + name);
            return -1;
        }
        if (!directories.containsKey(parentInode)) {
            System.err.println("Parent directory does not exist: " + parentInode);
            return -1;
        }
        if (hasDuplicateEntry(parentInode, name)) {
            System.err.println("File already exists: " + name);
            return -1;
        }
        int ino = allocInodeNumber();
        if (ino < 0) {
            System.err.println("Out of inodes!");
            return -1;
        }
        
        Inode inode = new Inode(ino, name, false, parentInode);
        inodeTable.put(ino, inode);
        
        List<DirectoryEntry> parentDir = directories.get(parentInode);
        if (parentDir != null) {
            parentDir.add(new DirectoryEntry(name, ino, false));
            inodeTable.get(parentInode).updateModifiedTime();
        }
        
        superblock.allocateInode();
        return ino;
    }
    
    public boolean writeFile(int inodeNumber, byte[] data) {
        rwLock.writeLock().lock();
        try {
            Inode inode = inodeTable.get(inodeNumber);
            if (inode == null || inode.isDirectory()) {
                return false;
            }
            if (data == null) {
                data = new byte[0];
            }

            int blocksNeeded = (data.length + BLOCK_SIZE - 1) / BLOCK_SIZE;
            boolean needIndirect = blocksNeeded > Inode.DIRECT_BLOCK_LIMIT;
            int totalNeeded = blocksNeeded + (needIndirect ? 1 : 0);

            // Copy-on-Write: verify free blocks exist BEFORE touching old blocks
            if (totalNeeded > superblock.getFreeBlocks()) {
                System.err.println("Out of disk space (CoW requires " + totalNeeded + " free blocks)!");
                return false;
            }

            List<Integer> newDirect = new ArrayList<>();
            List<Integer> newIndirectData = new ArrayList<>();
            int newIndirectPtr = -1;
            List<Integer> allocated = new ArrayList<>(totalNeeded);

            try {
                if (needIndirect) {
                    newIndirectPtr = allocBlockNumber();
                    if (newIndirectPtr < 0) {
                        throw new IllegalStateException("Failed to allocate indirect pointer block");
                    }
                    allocated.add(newIndirectPtr);
                    superblock.allocateBlock();
                }

                for (int i = 0; i < blocksNeeded; i++) {
                    int blockNum = allocBlockNumber();
                    if (blockNum < 0) {
                        throw new IllegalStateException("Out of disk space during CoW allocation");
                    }
                    allocated.add(blockNum);
                    superblock.allocateBlock();

                    DataBlock block = new DataBlock(blockNum);
                    int offset = i * BLOCK_SIZE;
                    int length = Math.min(BLOCK_SIZE, data.length - offset);
                    block.writeData(data, offset, length);
                    dataBlocks.put(blockNum, block);

                    if (i < Inode.DIRECT_BLOCK_LIMIT) {
                        newDirect.add(blockNum);
                    } else {
                        newIndirectData.add(blockNum);
                    }
                }
            } catch (RuntimeException ex) {
                for (int blk : allocated) {
                    dataBlocks.remove(blk);
                    freeBlockList.push(blk);
                    superblock.freeBlock();
                }
                System.err.println("CoW write aborted: " + ex.getMessage());
                return false;
            }

            List<Integer> oldBlocks = inode.getDataBlocks();
            int oldIndirectPtr = inode.getIndirectBlock();
            inode.setBlocks(newDirect, newIndirectPtr, newIndirectData);

            for (int blockNum : oldBlocks) {
                dataBlocks.remove(blockNum);
                freeBlockList.push(blockNum);
                superblock.freeBlock();
            }
            if (oldIndirectPtr >= 0) {
                dataBlocks.remove(oldIndirectPtr);
                freeBlockList.push(oldIndirectPtr);
                superblock.freeBlock();
            }

            inode.setFileSize(data.length);
            inode.updateModifiedTime();

            try {
                MessageDigest md = MessageDigest.getInstance("MD5");
                byte[] hash = md.digest(data);
                StringBuilder sb = new StringBuilder();
                for (byte b : hash) {
                    sb.append(String.format("%02x", b));
                }
                inode.setChecksum(sb.toString());
            } catch (Exception e) {
                // Ignore checksum error
            }

            return true;
        } finally {
            rwLock.writeLock().unlock();
        }
    }

    public byte[] readFile(int inodeNumber) {
        rwLock.readLock().lock();
        try {
            Inode inode = inodeTable.get(inodeNumber);
            if (inode == null || inode.isDirectory()) {
                return null;
            }

            inode.updateAccessTime();

            byte[] result = new byte[inode.getFileSize()];
            int offset = 0;

            for (int blockNum : inode.getDataBlocks()) {
                DataBlock block = dataBlocks.get(blockNum);
                if (block != null) {
                    int length = Math.min(BLOCK_SIZE, result.length - offset);
                    block.readData(result, offset, length);
                    offset += length;
                }
            }

            return result;
        } finally {
            rwLock.readLock().unlock();
        }
    }

    public boolean deleteFile(int inodeNumber) {
        if (inodeNumber == 0) {
            System.err.println("Cannot delete root directory!");
            return false;
        }
        if (openFiles.contains(inodeNumber)) {
            System.err.println("Cannot delete open file: inode " + inodeNumber);
            return false;
        }
        Inode inode = inodeTable.get(inodeNumber);
        if (inode == null) {
            return false;
        }
        if (currentDirectory == inodeNumber) {
            currentDirectory = Math.max(0, inode.getParentInode());
        }
        
        if (inode.isDirectory()) {
            List<DirectoryEntry> entries = directories.get(inodeNumber);
            if (entries != null && !entries.isEmpty()) {
                System.err.println("Directory not empty!");
                return false;
            }
            directories.remove(inodeNumber);
        } else {
            // Free direct, indirect data blocks, and indirect pointer block
            for (int blockNum : inode.getDataBlocks()) {
                dataBlocks.remove(blockNum);
                freeBlockList.push(blockNum);
                superblock.freeBlock();
            }
            if (inode.getIndirectBlock() >= 0) {
                int ind = inode.getIndirectBlock();
                dataBlocks.remove(ind);
                freeBlockList.push(ind);
                superblock.freeBlock();
            }
            inode.clearAllBlocks();
        }
        
        // Remove from parent directory
        if (inode.getParentInode() >= 0) {
            List<DirectoryEntry> parentDir = directories.get(inode.getParentInode());
            if (parentDir != null) {
                parentDir.removeIf(entry -> entry.getInodeNumber() == inodeNumber);
                inodeTable.get(inode.getParentInode()).updateModifiedTime();
            }
        }
        
        inodeTable.remove(inodeNumber);
        freeInodeList.push(inodeNumber);
        superblock.freeInode();
        return true;
    }
    
    public void listDirectory(int inodeNumber) {
        List<DirectoryEntry> entries = directories.get(inodeNumber);
        if (entries == null) {
            System.out.println("Not a directory!");
            return;
        }
        
        Inode dirInode = inodeTable.get(inodeNumber);
        System.out.println("Directory: " + dirInode.getFileName());
        System.out.println();
        
        for (DirectoryEntry entry : entries) {
            Inode inode = inodeTable.get(entry.getInodeNumber());
            if (inode != null) {
                System.out.println(inode.toString());
            }
        }
    }
    
    public int findFile(String path) {
        if (path == null || path.isEmpty()) return -1;
        if (path.equals("/")) return 0;
        
        String[] parts = path.split("/");
        int currentInode = path.startsWith("/") ? 0 : currentDirectory;
        
        for (String part : parts) {
            if (part.isEmpty() || part.equals(".")) continue;
            if (part.equals("..")) {
                Inode cur = inodeTable.get(currentInode);
                if (cur != null && cur.getParentInode() >= 0) {
                    currentInode = cur.getParentInode();
                }
                continue;
            }
            
            List<DirectoryEntry> entries = directories.get(currentInode);
            if (entries == null) return -1;
            
            boolean found = false;
            for (DirectoryEntry entry : entries) {
                if (entry.getName().equals(part)) {
                    currentInode = entry.getInodeNumber();
                    found = true;
                    break;
                }
            }
            
            if (!found) return -1;
        }
        
        return currentInode;
    }
    
    public boolean copyFile(int srcInode, int destParent, String newName) {
        byte[] data = readFile(srcInode);
        if (data == null) return false;
        
        int newInode = createFile(newName, destParent);
        if (newInode < 0) return false;
        
        return writeFile(newInode, data);
    }
    
    public boolean moveFile(int inodeNumber, int newParent) {
        if (inodeNumber == 0 || inodeNumber == newParent) return false;
        Inode inode = inodeTable.get(inodeNumber);
        if (inode == null) return false;

        List<DirectoryEntry> newDir = directories.get(newParent);
        if (newDir == null || hasDuplicateEntry(newParent, inode.getFileName())) {
            return false;
        }

        // Prevent moving a directory into one of its own descendants
        if (inode.isDirectory()) {
            int probe = newParent;
            while (probe >= 0) {
                if (probe == inodeNumber) return false;
                Inode p = inodeTable.get(probe);
                probe = (p != null) ? p.getParentInode() : -1;
            }
        }

        int oldParent = inode.getParentInode();
        if (oldParent == newParent) return true;

        if (oldParent >= 0) {
            List<DirectoryEntry> oldDir = directories.get(oldParent);
            if (oldDir != null) {
                oldDir.removeIf(entry -> entry.getInodeNumber() == inodeNumber);
                Inode oldParentInode = inodeTable.get(oldParent);
                if (oldParentInode != null) oldParentInode.updateModifiedTime();
            }
        }

        newDir.add(new DirectoryEntry(inode.getFileName(), inodeNumber, inode.isDirectory()));
        inode.setParentInode(newParent);
        inode.updateModifiedTime();
        Inode newParentInode = inodeTable.get(newParent);
        if (newParentInode != null) newParentInode.updateModifiedTime();
        return true;
    }
    
    public void printStats() {
        System.out.println("\n╔════════════════════════════════════════════════════════════╗");
        System.out.println("║             MiniOS Filesystem Statistics                  ║");
        System.out.println("╚════════════════════════════════════════════════════════════╝");
        System.out.println();
        System.out.println(superblock);
        System.out.println("Used Space: " + (dataBlocks.size() * BLOCK_SIZE / 1024) + " KB");
        System.out.println("Free Space: " + (superblock.getFreeBlocks() * BLOCK_SIZE / 1024) + " KB");
        System.out.println("Inode Usage: " + ((MAX_INODES - superblock.getFreeInodes()) * 100 / MAX_INODES) + "%");
        System.out.println("Block Usage: " + ((MAX_BLOCKS - superblock.getFreeBlocks()) * 100 / MAX_BLOCKS) + "%");
    }
    
    public void defragment() {
        System.out.println("\n[FS] Starting defragmentation...");
        // Simple defragmentation: compact blocks
        Map<Integer, DataBlock> newBlocks = new HashMap<>();
        int newBlockNum = 0;
        
        for (Inode inode : inodeTable.values()) {
            if (!inode.isDirectory()) {
                List<Integer> newBlockList = new ArrayList<>();
                for (int oldBlock : inode.getDataBlocks()) {
                    DataBlock block = dataBlocks.get(oldBlock);
                    if (block != null) {
                        DataBlock newBlock = new DataBlock(newBlockNum);
                        System.arraycopy(block.getData(), 0, newBlock.getData(), 0, BLOCK_SIZE);
                        newBlocks.put(newBlockNum, newBlock);
                        newBlockList.add(newBlockNum);
                        newBlockNum++;
                    }
                }
                inode.getDataBlocks().clear();
                inode.getDataBlocks().addAll(newBlockList);
            }
        }
        
        dataBlocks = newBlocks;
        freeBlockList.clear();
        nextBlockNumber = newBlockNum;
        System.out.println("[FS] Defragmentation complete. Blocks compacted from scattered to " + newBlockNum);
    }
    
    // Main test method
    public static void main(String[] args) {
        System.out.println("╔════════════════════════════════════════════════════════════╗");
        System.out.println("║        MiniOS Filesystem Simulator v4.4 Enhanced          ║");
        System.out.println("╚════════════════════════════════════════════════════════════╝");
        System.out.println();
        
        FileSystemSimulator fs = new FileSystemSimulator();
        
        // Create directory structure
        System.out.println("[FS] Creating directory structure...");
        int bin = fs.createDirectory("bin", 0);
        int etc = fs.createDirectory("etc", 0);
        int home = fs.createDirectory("home", 0);
        int usr = fs.createDirectory("usr", 0);
        int dev = fs.createDirectory("dev", 0);
        int tmp = fs.createDirectory("tmp", 0);
        
        // Create subdirectories
        int usrBin = fs.createDirectory("bin", usr);
        int usrLib = fs.createDirectory("lib", usr);
        int homeUser = fs.createDirectory("user", home);
        
        // Create files
        System.out.println("[FS] Creating files...");
        int readme = fs.createFile("README.md", 0);
        String readmeContent = "# MiniOS v4.4\n\nWelcome to MiniOS Enhanced!\n\n" +
                              "This is an advanced educational operating system.\n\n" +
                              "Features:\n- Memory Management\n- Process Scheduling\n" +
                              "- Filesystem\n- Network Stack\n";
        fs.writeFile(readme, readmeContent.getBytes());
        
        int config = fs.createFile("config.sys", etc);
        String configContent = "# MiniOS Configuration\n" +
                              "KERNEL_MODE=protected\n" +
                              "MEMORY_SIZE=256MB\n" +
                              "FILESYSTEM=ext2\n" +
                              "DEVICE_DRIVERS=keyboard,disk,timer,rtc\n";
        fs.writeFile(config, configContent.getBytes());
        
        int bootScript = fs.createFile("boot.sh", etc);
        String bootContent = "#!/bin/sh\n" +
                            "echo \"Booting MiniOS...\"\n" +
                            "init_drivers\n" +
                            "mount_filesystem /\n" +
                            "start_services\n";
        fs.writeFile(bootScript, bootContent.getBytes());
        
        // Demo file operations
        System.out.println("\n[FS] Listing root directory:");
        fs.listDirectory(0);
        
        System.out.println("\n[FS] Listing /etc directory:");
        fs.listDirectory(etc);
        
        System.out.println("\n[FS] Reading README.md:");
        byte[] data = fs.readFile(readme);
        if (data != null) {
            System.out.println(new String(data));
        }
        
        // Copy file
        System.out.println("\n[FS] Copying README.md to /home/user/");
        fs.copyFile(readme, homeUser, "README_copy.md");
        
        System.out.println("\n[FS] Listing /home/user:");
        fs.listDirectory(homeUser);
        
        // Statistics
        fs.printStats();
        
        // Multi-block write/read integrity test (> 2 blocks = 10 KB)
        int bigFile = fs.createFile("large_payload.bin", tmp);
        byte[] payload = new byte[10240];
        for (int i = 0; i < payload.length; i++) {
            payload[i] = (byte)((i * 31 + 7) & 0xFF);
        }
        fs.writeFile(bigFile, payload);
        byte[] readBack = fs.readFile(bigFile);
        boolean multiBlockOk = Arrays.equals(payload, readBack);
        System.out.println("\n[FS] Multi-block (10 KB) integrity check: " + (multiBlockOk ? "PASS" : "FAIL"));

        // Defragment & re-verify
        fs.defragment();
        boolean postDefragOk = Arrays.equals(payload, fs.readFile(bigFile));
        System.out.println("[FS] Post-defrag integrity check: " + (postDefragOk ? "PASS" : "FAIL"));
        
        System.out.println("\n[FS] Filesystem operations completed successfully!");
    }
}
