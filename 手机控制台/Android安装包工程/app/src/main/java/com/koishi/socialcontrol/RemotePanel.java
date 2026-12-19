package com.koishi.socialcontrol;

import android.app.Activity;
import android.app.AlertDialog;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.Drawable;
import android.view.Gravity;
import android.view.View;
import android.widget.*;
import org.json.JSONObject;
import java.io.InputStream;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

final class RemotePanel {
    private final Activity app;
    private final Runnable legacy;
    private final int white=Color.rgb(239,250,245), mint=Color.rgb(146,233,202),
        dim=Color.rgb(164,190,192), gold=Color.rgb(255,209,151), dark=Color.rgb(12,26,35);
    private TextView status, summary, refresh;
    private final TextView[] states=new TextView[2], buttons=new TextView[2], details=new TextView[2];
    private final String[] names={"电脑端","云端"};
    private final String[] features={"视频分析  ·  评论互动","私信聊天  ·  定时问候  ·  生日祝福"};
    private final String[] codes={"pc","cloud"};
    private final String[] actions={"",""};
    private boolean busy;
    private long updated;

    RemotePanel(Activity activity, Runnable settings) { app=activity; legacy=settings; }
    static boolean configured(Activity activity) {
        try (InputStream file=activity.getAssets().open(DeviceLink.CONFIG)) { return file.available()>0; }
        catch (Exception e) { return false; }
    }
    private int dp(int v) { return Math.round(v*app.getResources().getDisplayMetrics().density); }
    private GradientDrawable box(int color,int radius) {
        GradientDrawable d=new GradientDrawable();
        d.setColor(color); d.setCornerRadius(dp(radius));
        return d;
    }
    private TextView label(String value, int size, int color, boolean bold) {
        TextView text=new TextView(app);
        text.setText(value); text.setTextSize(size); text.setTextColor(color);
        text.setIncludeFontPadding(false); text.setLineSpacing(dp(3),1);
        if(bold) text.setTypeface(Typeface.DEFAULT_BOLD);
        return text;
    }
    private LinearLayout layout(boolean row) {
        LinearLayout l=new LinearLayout(app);
        l.setOrientation(row?LinearLayout.HORIZONTAL:LinearLayout.VERTICAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }
    private void add(LinearLayout parent, View child, int gap) {
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);
        p.topMargin=dp(gap); parent.addView(child,p);
    }
    private TextView button(String text) {
        TextView b=label(text,15,mint,true);
        b.setGravity(Gravity.CENTER); b.setMinHeight(dp(48)); b.setFocusable(true);
        b.setBackground(box(Color.rgb(32,64,69),14));
        return b;
    }
    void show() {
        ScrollView outer=new ScrollView(app);
        outer.setBackgroundColor(dark);
        outer.setFillViewport(true);
        LinearLayout page=layout(false);
        page.setGravity(Gravity.TOP);
        outer.addView(page,new ScrollView.LayoutParams(-1,-2));
        page.setPadding(dp(20),dp(14),dp(20),dp(26));
        outer.setOnApplyWindowInsetsListener((v,insets)->{
            page.setPadding(dp(20),Math.max(dp(14),insets.getSystemWindowInsetTop()+dp(12)),
                dp(20),dp(26)+insets.getSystemWindowInsetBottom());
            return insets;
        });
        FrameLayout top=new FrameLayout(app);
        top.setBackground(new GradientDrawable(GradientDrawable.Orientation.TL_BR,
            new int[]{Color.rgb(29,71,75),Color.rgb(22,43,55),Color.rgb(17,32,43)}));
        top.setOutlineProvider(android.view.ViewOutlineProvider.BACKGROUND);
        ((GradientDrawable)top.getBackground()).setCornerRadius(dp(24));
        top.setClipToOutline(true);
        try(InputStream photo=app.getAssets().open("panel.png")) {
            ImageView portrait=new ImageView(app);
            portrait.setImageDrawable(Drawable.createFromStream(photo,null));
            portrait.setScaleType(ImageView.ScaleType.CENTER_CROP);
            top.addView(portrait,new FrameLayout.LayoutParams(dp(125),dp(188),Gravity.RIGHT|Gravity.TOP));
        } catch(Exception ignored) { }
        LinearLayout title=layout(false);
        title.setPadding(dp(19),dp(23),dp(2),dp(23));
        add(title,label("一 只 恋 妖 精",12,mint,true),0);
        add(title,label("恋恋控制台",26,white,true),12);
        summary=label("正在连接…",13,dim,false); add(title,summary,12);
        top.addView(title,new FrameLayout.LayoutParams(-1,-2,Gravity.LEFT|Gravity.CENTER_VERTICAL));
        page.addView(top,new LinearLayout.LayoutParams(-1,dp(152)));
        TextView full=button("完整控制台   ·   16 个功能页   ›");
        full.setBackground(box(mint,15));
        full.setTextColor(dark);
        full.setOnClickListener(v->app.startActivity(new android.content.Intent(app,MobileConsole.class)));
        add(page,full,14);
        TextView activity=button("最近评论与回复   ›");
        activity.setBackground(box(Color.rgb(34,63,72),15));
        activity.setTextColor(mint);
        activity.setOnClickListener(v->app.startActivity(
            new android.content.Intent(app,MobileConsole.class).putExtra("comments",true)));
        add(page,activity,10);
        for(int i=0;i<2;i++) {
            final int index=i;
            LinearLayout card=layout(false);
            card.setBackground(box(Color.rgb(23,42,54),21));
            card.setPadding(dp(18),dp(17),dp(18),dp(15));
            LinearLayout row=layout(true);
            row.addView(label(names[i],19,white,true),new LinearLayout.LayoutParams(0,-2,1));
            states[i]=label("查询中",14,dim,true);
            row.addView(states[i]);
            add(card,row,0);
            add(card,label(features[i],13,dim,false),7);
            details[i]=label(" ",13,dim,false);
            add(card,details[i],7);
            buttons[i]=button("请稍候"); buttons[i].setEnabled(false);
            buttons[i].setOnClickListener(v->confirm(index));
            add(card,buttons[i],14); add(page,card,14);
        }
        status=label("正在核对设备身份",13,dim,false);
        status.setGravity(Gravity.CENTER); status.setPadding(0,dp(5),0,dp(4));
        add(page,status,13);
        refresh=button("刷新状态"); refresh.setTextColor(dark); refresh.setBackground(box(mint,15));
        refresh.setOnClickListener(v->load("status")); add(page,refresh,12);
        TextView settings=button("其他连接方式");
        settings.setTextColor(dim); settings.setBackgroundColor(Color.TRANSPARENT);
        settings.setOnClickListener(v->{ if(!busy) legacy.run(); });
        add(page,settings,4);
        app.setContentView(outer);
        load("status");
    }
    private void confirm(int i) {
        if(busy||actions[i].isEmpty()) return;
        if(android.os.SystemClock.elapsedRealtime()-updated>60000) {
            Toast.makeText(app,"状态已过期，请刷新后再操作",Toast.LENGTH_SHORT).show();
            load("status"); return;
        }
        String action=actions[i];
        String verb=action.endsWith("_start")?"启动":"暂停";
        String note=i==0?"仅影响电脑上的视频和评论任务。手机连接仍会保留。":"仅影响云端私信和定时问候。暂停期间不会处理新消息。";
        new AlertDialog.Builder(app).setTitle(verb+names[i]+"机器人？")
            .setMessage(note).setNegativeButton("取消",null)
            .setPositiveButton("确认"+verb,(d,w)->{ if(!busy && action.equals(actions[i])) load(action); }).show();
    }
    private void load(String operation) {
        if(busy) return;
        busy=true; refresh.setEnabled(false); refresh.setText("正在检查…");
        status.setText("status".equals(operation)?"正在获取最新状态":"正在等待操作回执，请勿重复点击");
        for(TextView b:buttons) b.setEnabled(false);
        new Thread(()->{
            JSONObject data=null;
            String error="设备密钥";
            try {
                data=new DeviceLink(app).request(app,operation);
            } catch(DeviceLink.LinkException e) { error=e.stage; }
              catch(Exception | LinkageError ignored) { }
            final String message=error;
            final JSONObject response=data;
            app.runOnUiThread(()->{
                if(app.isFinishing()||app.isDestroyed()) return;
                busy=false; refresh.setEnabled(true); refresh.setText("刷新状态");
                if(response==null) {
                    summary.setText("暂未连接");
                    status.setText("设备配对".equals(message)?"等待电脑完成设备配对，请稍后刷新":
                        message+"未完成，请检查网络后刷新"+("status".equals(operation)?"":"。操作结果待核实"));
                    for(int i=0;i<2;i++) update(i,null);
                    return;
                }
                String stamp=new SimpleDateFormat("HH:mm:ss",Locale.CHINA).format(new Date());
                summary.setText(response.optString("network")+"   ·   "+stamp);
                updated=android.os.SystemClock.elapsedRealtime();
                for(int i=0;i<2;i++) update(i,response.optJSONObject(codes[i]));
                String result=response.optString("result");
                String note="已更新状态，两个服务可单独控制";
                if("busy".equals(result)) note="有任务正在处理，请稍后再试";
                else if("accepted".equals(result)) note="操作已受理，请刷新核对服务状态";
                else if(!"ok".equals(result)) note="未能确认操作结果，请先刷新核实";
                status.setText(note);
            });
        },"koishi-control").start();
    }
    private void update(int i,JSONObject value) {
        String state=value==null?"unknown":value.optString("state","unknown");
        boolean on="running".equals(state), off="stopped".equals(state);
        boolean partial="partial".equals(state);
        String title=on?"运行中":off?"已暂停":partial?"需检查":"offline".equals(state)?"未连接":"状态未知";
        String detail=i==0?"电脑需开机联网并登录系统":"云端可独立运行";
        if(i==0 && value!=null && (on||partial)) detail="进程在线 "+value.optInt("active")+" / "+value.optInt("total");
        if(i==1 && value!=null && (on||partial)) {
            int age=value.optInt("age",-1);
            detail=age<0?"正在等待服务心跳":"上次心跳 "+age+" 秒前";
            if(value.optBoolean("paused")) detail+="   ·   平台冷却中";
        }
        states[i].setText("●  "+title);
        states[i].setTextColor(on?mint:off||partial?gold:dim);
        details[i].setText(detail);
        boolean enabled=(on||partial||off) && value.optBoolean("controllable",false);
        actions[i]=enabled?codes[i]+(off?"_start":"_stop"):"";
        buttons[i].setEnabled(enabled);
        buttons[i].setText(enabled?(off?"启动":"暂停")+names[i]+"机器人":value!=null&&value.optBoolean("busy")?"任务进行中":"暂不可操作");
        buttons[i].setTextColor(!enabled?dim:off?mint:gold);
        buttons[i].setBackground(box(!enabled?Color.rgb(35,52,63):off?Color.rgb(29,69,66):Color.rgb(65,55,48),14));
    }
}
