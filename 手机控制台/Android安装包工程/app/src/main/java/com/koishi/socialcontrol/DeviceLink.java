package com.koishi.socialcontrol;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import com.jcraft.jsch.ChannelExec;
import com.jcraft.jsch.Identity;
import com.jcraft.jsch.JSch;
import com.jcraft.jsch.Session;
import com.jcraft.jsch.SocketFactory;
import org.json.JSONObject;
import java.io.*;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.interfaces.RSAPublicKey;

/** The installation contains a host public key only. The device signs inside Android Keystore. */
final class DeviceLink implements Identity {
    static final String CONFIG = "console-server.json";
    private static final String ALIAS = "koishi-phone-control-v1";
    private final PrivateKey key;
    private final byte[] blob;
    private static byte[] bytes(String s) { return s.getBytes(StandardCharsets.UTF_8); }
    private static byte[] fields(byte[]... input) {
        ByteArrayOutputStream result = new ByteArrayOutputStream();
        try {
            DataOutputStream out = new DataOutputStream(result);
            for (byte[] value : input) { out.writeInt(value.length); out.write(value); }
        } catch (IOException e) { throw new IllegalStateException(e); }
        return result.toByteArray();
    }
    private static String read(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] data = new byte[512];
        for (int n; (n = in.read(data)) >= 0;) {
            if (out.size() + n > 131072) throw new IOException("size");
            out.write(data, 0, n);
        }
        return out.toString("UTF-8");
    }
    DeviceLink(Context context) throws Exception {
        KeyStore store = KeyStore.getInstance("AndroidKeyStore");
        store.load(null);
        if (!store.containsAlias(ALIAS)) {
            KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA", "AndroidKeyStore");
            generator.initialize(new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                .setKeySize(2048).setDigests(KeyProperties.DIGEST_SHA256, KeyProperties.DIGEST_SHA512)
                .setSignaturePaddings(KeyProperties.SIGNATURE_PADDING_RSA_PKCS1).build());
            generator.generateKeyPair();
        }
        key = (PrivateKey)store.getKey(ALIAS, null);
        RSAPublicKey pk = (RSAPublicKey)store.getCertificate(ALIAS).getPublicKey();
        blob = fields(bytes("ssh-rsa"), pk.getPublicExponent().toByteArray(), pk.getModulus().toByteArray());
        File dir = context.getExternalFilesDir(null);
        if (dir != null && !new File(dir,"control-device.pub").exists()) {
            try (FileOutputStream out = new FileOutputStream(new File(dir, "control-device.pub"))) {
                out.write(bytes("ssh-rsa " + Base64.encodeToString(blob, Base64.NO_WRAP)));
            }
        }
    }
    @Override public String getAlgName() { return "ssh-rsa"; }
    @Override public String getName() { return ALIAS; }
    @Override public boolean isEncrypted() { return false; }
    @Override public boolean setPassphrase(byte[] data) { return false; }
    @Override public byte[] getPublicKeyBlob() { return blob.clone(); }
    @Override public void clear() { }
    @Override public byte[] getSignature(byte[] data) { return null; }
    @Override public byte[] getSignature(byte[] data, String algorithm) {
        if (!"rsa-sha2-256".equals(algorithm) && !"rsa-sha2-512".equals(algorithm)) return null;
        try {
            Signature signer = Signature.getInstance("rsa-sha2-256".equals(algorithm) ? "SHA256withRSA" : "SHA512withRSA");
            signer.initSign(key);
            signer.update(data);
            return fields(bytes(algorithm), signer.sign());
        } catch (GeneralSecurityException e) { return null; }
    }
    static class LinkException extends Exception {
        final String stage;
        LinkException(String reason) { stage = reason; }
    }
    JSONObject request(Context context, String operation) throws LinkException {
        String stage = "连接配置";
        Session session = null;
        ChannelExec channel = null;
        try {
            if (!operation.matches("status|(?:pc|cloud)_(?:start|stop)|panel:[A-Za-z0-9_-]{1,1500}")) throw new IOException();
            JSONObject cfg;
            try (InputStream stream = context.getAssets().open(CONFIG)) { cfg = new JSONObject(read(stream)); }
            String host = cfg.getString("host");
            int port = cfg.getInt("port");
            String pin = (port == 22 ? host : "[" + host + "]:" + port) + " " + cfg.getString("key") + "\n";
            JSch client = new JSch();
            client.setKnownHosts(new ByteArrayInputStream(bytes(pin)));
            client.addIdentity(this, null);
            session = client.getSession(cfg.getString("user"), host, port);
            session.setConfig("StrictHostKeyChecking", "yes");
            session.setConfig("PreferredAuthentications", "publickey");
            session.setConfig("PubkeyAcceptedAlgorithms", "rsa-sha2-256,rsa-sha2-512");
            session.setConfig("server_host_key", "ecdsa-sha2-nistp256");
            session.setConfig("kex", "ecdh-sha2-nistp256");
            session.setConfig("cipher.c2s", "aes128-ctr");
            session.setConfig("cipher.s2c", "aes128-ctr");
            session.setConfig("mac.c2s", "hmac-sha2-256");
            session.setConfig("mac.s2c", "hmac-sha2-256");
            stage = "手机网络";
            ConnectivityManager cm = context.getSystemService(ConnectivityManager.class);
            Network network = cm.getActiveNetwork();
            NetworkCapabilities caps = cm.getNetworkCapabilities(network);
            if (network == null || caps == null) throw new IOException();
            String transport = caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) ? "VPN"
                : caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) ? "手机流量"
                : caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) ? "Wi-Fi" : "网络";
            session.setSocketFactory(new SocketFactory() {
                public Socket createSocket(String h, int p) throws IOException {
                    Socket s = network.getSocketFactory().createSocket();
                    try { s.connect(new InetSocketAddress(h, p), 9000); return s; }
                    catch (IOException e) { s.close(); throw e; }
                }
                public InputStream getInputStream(Socket s) throws IOException { return s.getInputStream(); }
                public OutputStream getOutputStream(Socket s) throws IOException { return s.getOutputStream(); }
            });
            stage = "加密连接";
            session.setTimeout(25000);
            session.connect(12000);
            stage = "控制服务";
            channel = (ChannelExec)session.openChannel("exec");
            channel.setPty(false);
            channel.setCommand(operation);
            InputStream input = channel.getInputStream();
            channel.connect(8000);
            JSONObject result = new JSONObject(read(input));
            if (result.optInt("version") != 1) throw new IOException();
            result.put("network", transport);
            return result;
        } catch (Exception | LinkageError e) {
            String message = String.valueOf(e.getMessage());
            if (message.contains("Auth fail") || message.contains("Auth cancel")) stage = "设备配对";
            else if (message.contains("HostKey") || message.contains("hostkey")) stage = "服务器身份校验";
            else if (e instanceof LinkageError) stage = "设备兼容性";
            throw new LinkException(stage);
        } finally {
            if (channel != null) channel.disconnect();
            if (session != null) session.disconnect();
        }
    }
}
